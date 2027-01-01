# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Notion "Markdown & CSV" export importer (#2493).

Pure filesystem importer: scans an unzipped Notion export staged inside the
vault, normalizes the page-id-suffixed names Notion emits, converts the
export-only markup (HTML callouts, ``<unknown>`` embed placeholders), remaps
internal links onto the target vault tree and writes the result through the
confinement helpers in ``services.vault_paths``.

Pipeline:

1. ``scan_export`` walks the export tree and builds the plan — one entry per
   source file mapped to its normalized vault-relative target — plus the link
   map used to rewrite internal links.
2. ``run_import`` executes the plan: ``.md`` pages are converted and written,
   database ``.csv`` files become a generated ``<db> — index.md`` Markdown
   table, and every other file is copied verbatim as an attachment.

Dedupe/collision policy (never overwrite user content):

- identical existing content → ``skipped``;
- different existing content → ``skipped`` + warning, except importer-owned
  generated files (CSV index pages carry a ``<!-- notion-import:index -->``
  marker), which are safe to regenerate → ``updated``;
- the report is ``{created, updated, skipped, failed, warnings[]}`` where the
  first four are lists of vault-relative target paths.
"""

import csv
import logging
import os
import posixpath
import re
import stat
import tempfile
import zipfile
from dataclasses import dataclass, field
from urllib.parse import quote, unquote

from services.vault_paths import (
    get_effective_vault_path,
    open_confined_vault_file,
    resolve_confined_source_path,
)

logger = logging.getLogger(__name__)

DEFAULT_TARGET_FOLDER = "Notion"
INDEX_MARKER = "<!-- notion-import:index -->"

# Every file/folder name in a Notion export carries a `` <32-hex-page-id>``
# suffix — strip it when normalizing onto the target tree.
_PAGE_ID_SUFFIX = re.compile(r"(^|\s)[0-9a-fA-F]{32}$")
# Database exports add an optional ``_all`` rollup csv (``<Name> <id>_all.csv``)
# which is a superset of the base ``<Name> <id>.csv``.
_ALL_CSV_SUFFIX = "_all"

_MD_LINK_RE = re.compile(r"(!?)\[([^\]]*)\]\((<[^>]+>|[^)]+)\)")
_URL_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_UNKNOWN_BLOCK_RE = re.compile(r"<unknown\b[^>]*/>|<unknown\b[^>]*>.*?</unknown>", re.DOTALL)
_CALLOUT_RE = re.compile(r"<aside\b[^>]*>(.*?)</aside>", re.DOTALL)
_ATTR_URL_RE = re.compile(r"""url\s*=\s*["']([^"']*)["']""")
_IMG_ALT_RE = re.compile(r"<img\b[^>]*\balt\s*=\s*[\"']([^\"']*)[\"'][^>]*/?>")
_IMG_RE = re.compile(r"<img\b[^>]*/?>")


def normalize_name(name: str) -> str:
    """Normalize one Notion-exported file/folder name.

    Decodes ``%XX`` escapes (link-style encoding occasionally leaks into
    filenames) and strips the trailing 32-hex page-id suffix.
    """
    return _PAGE_ID_SUFFIX.sub("", unquote(name)).strip()


def _normalize_segments(rel: str) -> list[str] | None:
    """Normalize every segment of an export-relative POSIX path.

    Returns ``None`` when a segment normalizes to something unsafe (empty,
    ``.``/``..``, hidden) — the file is then skipped with a warning rather
    than being routed somewhere unexpected.
    """
    parts: list[str] = []
    for raw in rel.split("/"):
        seg = normalize_name(raw)
        if not seg or seg in (".", "..") or seg.startswith("."):
            return None
        parts.append(seg)
    return parts or None


def _normalize_file_rel(rel: str) -> str | None:
    """Normalize ``dir/name <id>.ext`` → ``dir/name.ext`` (POSIX, export-rel)."""
    parent, _, leaf = rel.rpartition("/")
    stem, dot, ext = leaf.rpartition(".")
    if not dot:
        # Extensionless file: the whole leaf is the stem.
        stem, ext = leaf, ""
    leaf_parts = _normalize_segments(stem)
    if leaf_parts is None:
        return None
    normalized_leaf = f"{leaf_parts[0]}.{ext}" if ext else leaf_parts[0]
    if not parent:
        return normalized_leaf
    dir_parts = _normalize_segments(parent)
    if dir_parts is None:
        return None
    return "/".join([*dir_parts, normalized_leaf])


def convert_unknown_blocks(content: str) -> str:
    """Replace Notion ``<unknown …/>`` embed placeholders with a callout.

    Unsupported embeds (e.g. Figma, maps) export as ``<unknown url="…"
    alt="…"/>`` elements that render as raw HTML; surface them as an
    Obsidian warning callout instead.
    """

    def _repl(match: re.Match[str]) -> str:
        url_m = _ATTR_URL_RE.search(match.group(0))
        url = url_m.group(1) if url_m else "unknown source"
        return f"> [!warning] Unsupported Notion embed: {url}"

    return _UNKNOWN_BLOCK_RE.sub(_repl, content)


def convert_callouts(content: str) -> str:
    """Convert Notion HTML callouts (``<aside>``) to Obsidian ``> [!note]`` blocks."""

    def _repl(match: re.Match[str]) -> str:
        inner = _IMG_ALT_RE.sub(r"\1 ", match.group(1))
        inner = _IMG_RE.sub("", inner).strip()
        lines = [f"> {line.rstrip()}" if line.strip() else ">" for line in inner.splitlines()]
        return "\n".join(["> [!note]", *lines])

    return _CALLOUT_RE.sub(_repl, content)


def rewrite_links(content: str, source_rel: str, link_map: dict[str, str], warnings: list[str]) -> str:
    """Remap internal Markdown/image links onto the normalized target tree.

    ``source_rel`` is the source file's export-relative POSIX path;
    ``link_map`` maps export-relative POSIX paths to their vault-relative
    target. External URLs (``http(s)``, ``mailto:``, any scheme), pure
    ``#anchor`` links and unresolved targets pass through unchanged —
    unresolved ones with a warning.
    """
    base_dir = posixpath.dirname(source_rel)

    def _repl(match: re.Match[str]) -> str:
        bang, text, dest = match.group(1), match.group(2), match.group(3).strip()
        bracketed = dest.startswith("<")
        raw = dest[1:-1] if bracketed and dest.endswith(">") else dest
        href, _, _title = raw.partition(" ")
        if not href or href.startswith("#") or _URL_SCHEME_RE.match(href):
            return match.group(0)
        decoded = unquote(href)
        path_part, sep, fragment = decoded.partition("#")
        resolved = posixpath.normpath(posixpath.join(base_dir, path_part))
        target = link_map.get(resolved)
        if target is None:
            warnings.append(f"{source_rel}: link target not found in export: {href}")
            return match.group(0)
        new_href = quote(target, safe="/") + (sep + fragment if sep else "")
        return f"{bang}[{text}]({new_href})"

    return _MD_LINK_RE.sub(_repl, content)


def handle_csv(path: str, db_name: str) -> str | None:
    """Render a Notion database CSV as a Markdown index table.

    Returns ``None`` on parse failure/empty input — the caller reports a
    skipped entry + warning instead of aborting the import.
    """
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
    except (OSError, UnicodeDecodeError, csv.Error):
        return None
    if not rows or not any(cell.strip() for cell in rows[0]):
        return None

    def _cell(value: str) -> str:
        return value.replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>").strip()

    out = [INDEX_MARKER, "", f"# {db_name}", ""]
    out.append("| " + " | ".join(_cell(h) or " " for h in rows[0]) + " |")
    out.append("| " + " | ".join("---" for _ in rows[0]) + " |")
    for row in rows[1:]:
        padded = [*row, *([""] * (len(rows[0]) - len(row)))]
        out.append("| " + " | ".join(_cell(c) for c in padded[: len(rows[0])]) + " |")
    return "\n".join(out) + "\n"


@dataclass
class _PlanEntry:
    """One source file mapped to its normalized vault-relative target."""

    source_abs: str
    source_rel: str
    kind: str  # "page" | "csv" | "attachment"
    target_rel: str = ""  # POSIX, vault-relative (includes the target folder)
    csv_is_all: bool = False


@dataclass
class _Plan:
    entries: list[_PlanEntry] = field(default_factory=list)
    link_map: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def scan_export(root: str, target_folder: str, user_id: int | None = 1) -> _Plan:
    """Walk the export tree and build the normalized write plan.

    ``root`` is the already-confined absolute export directory. Returns a
    ``_Plan``: entries in stable order + ``link_map`` (export-rel POSIX →
    vault-rel POSIX target) for link rewriting.
    """
    plan = _Plan()
    vault_root = get_effective_vault_path(user_id)
    target_abs = os.path.realpath(os.path.join(vault_root, *target_folder.split("/"))) if vault_root else ""
    csv_groups: dict[str, list[_PlanEntry]] = {}
    seen_targets: dict[str, str] = {}

    # codeql[py/path-injection] — root is vault-confined by resolve_confined_source_path (realpath+commonpath)
    for dirpath, dirnames, filenames in os.walk(root):
        # Never descend into hidden dirs or back into the import target.
        dirnames[:] = [
            d
            for d in dirnames
            if not d.startswith(".")
            # codeql[py/path-injection] — dirpath stays inside the vault-confined root
            and os.path.join(dirpath, d) != target_abs
            # codeql[py/path-injection] — dirpath stays inside the vault-confined root
            and not os.path.islink(os.path.join(dirpath, d))
        ]
        for filename in sorted(filenames):
            if filename.startswith("."):
                continue
            # codeql[py/path-injection] — dirpath stays inside the vault-confined root
            source_abs = os.path.join(dirpath, filename)
            source_rel = os.path.relpath(source_abs, root).replace(os.sep, "/")
            # codeql[py/path-injection] — source_abs derives from the vault-confined root
            if os.path.islink(source_abs):
                plan.warnings.append(f"skipped symlink: {source_rel}")
                continue
            lower = filename.lower()
            if lower.endswith(".md"):
                kind = "page"
            elif lower.endswith(".csv"):
                kind = "csv"
            else:
                kind = "attachment"

            entry = _PlanEntry(source_abs=source_abs, source_rel=source_rel, kind=kind)
            if kind == "csv":
                stem = filename[: -len(".csv")]
                if stem.endswith(_ALL_CSV_SUFFIX):
                    entry.csv_is_all = True
                    stem = stem[: -len(_ALL_CSV_SUFFIX)]
                db_name = normalize_name(stem)
                if not db_name:
                    plan.warnings.append(f"skipped csv with unusable name: {source_rel}")
                    continue
                entry.target_rel = f"{target_folder}/{db_name}/{db_name} — index.md"
                csv_groups.setdefault(db_name, []).append(entry)
            else:
                normalized_rel = _normalize_file_rel(source_rel)
                if normalized_rel is None:
                    plan.warnings.append(f"skipped file with unusable normalized path: {source_rel}")
                    continue
                entry.target_rel = f"{target_folder}/{normalized_rel}"

            other = seen_targets.get(entry.target_rel)
            if other is not None and kind != "csv":
                plan.warnings.append(f"skipped {source_rel}: normalized target collides with {other}")
                continue
            seen_targets.setdefault(entry.target_rel, source_rel)
            plan.entries.append(entry)
            plan.link_map[source_rel] = entry.target_rel

    # Database exports ship both ``<db> <id>.csv`` and ``<db> <id>_all.csv``;
    # keep only the most complete variant per database index.
    for db_name, group in csv_groups.items():
        if len(group) <= 1:
            continue
        keep = next((e for e in group if e.csv_is_all), group[0])
        for entry in group:
            if entry is not keep:
                plan.entries.remove(entry)
                plan.warnings.append(f"skipped csv {entry.source_rel}: {db_name} index built from {keep.source_rel}")
    plan.entries.sort(key=lambda e: e.source_rel)
    return plan


def _atomic_write_bytes(path: str, data: bytes) -> None:
    """Binary twin of ``joidy_vault_writer._atomic_write_text`` for attachments."""
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "wb") as tmp:
            tmp.write(data)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _is_regenerated_index(resolved: str, user_id: int | None = 1) -> bool:
    """True when the existing file is one of our generated index pages."""
    try:
        with open_confined_vault_file(resolved, "r", user_id=user_id) as f:
            head = f.read(len(INDEX_MARKER) + 16)
    except (OSError, UnicodeDecodeError):
        return False
    return head.lstrip().startswith(INDEX_MARKER)


def _emit_text(
    resolved: str,
    target_rel: str,
    content: str,
    *,
    generated: bool,
    dry_run: bool,
    report: dict,
    user_id: int | None = 1,
) -> None:
    """Write one text file, honoring the dedupe/collision policy."""
    existing: str | None = None
    try:
        with open_confined_vault_file(resolved, "r", user_id=user_id) as f:
            existing = f.read()
    except FileNotFoundError:
        existing = None
    except (OSError, UnicodeDecodeError):
        report["skipped"].append(target_rel)
        report["warnings"].append(f"skipped {target_rel}: existing target is not readable UTF-8")
        return

    if existing is not None:
        if existing == content:
            report["skipped"].append(target_rel)
            return
        if not (generated and _is_regenerated_index(resolved, user_id)):
            report["skipped"].append(target_rel)
            report["warnings"].append(f"skipped {target_rel}: existing file differs — not overwriting user content")
            return
        if not dry_run:
            try:
                with open_confined_vault_file(resolved, "w", user_id=user_id) as f:
                    f.write(content)
            except OSError:
                logger.warning("Import write failed: %s", resolved, exc_info=True)
                report["failed"].append(target_rel)
                return
        report["updated"].append(target_rel)
        return

    if not dry_run:
        try:
            with open_confined_vault_file(resolved, "w", create_parents=True, user_id=user_id) as f:
                f.write(content)
        except OSError:
            logger.warning("Import write failed: %s", resolved, exc_info=True)
            report["failed"].append(target_rel)
            return
    report["created"].append(target_rel)


def _emit_bytes(resolved: str, target_rel: str, data: bytes, *, dry_run: bool, report: dict) -> None:
    """Copy one attachment, honoring the dedupe/collision policy."""
    try:
        with open(resolved, "rb") as f:
            existing = f.read()
    except FileNotFoundError:
        existing = None
    except OSError:
        report["skipped"].append(target_rel)
        report["warnings"].append(f"skipped {target_rel}: existing target is unreadable")
        return

    if existing is not None:
        if existing == data:
            report["skipped"].append(target_rel)
            return
        report["skipped"].append(target_rel)
        report["warnings"].append(f"skipped {target_rel}: existing file differs — not overwriting user content")
        return

    if not dry_run:
        try:
            _atomic_write_bytes(resolved, data)
        except OSError:
            logger.warning("Import attachment write failed: %s", resolved, exc_info=True)
            report["failed"].append(target_rel)
            return
    report["created"].append(target_rel)


def _resolve_target(vault_root: str, target_rel: str, user_id: int | None = 1) -> str | None:
    candidate = os.path.join(vault_root, *target_rel.split("/"))
    return resolve_confined_source_path(candidate, require_markdown=target_rel.lower().endswith(".md"), user_id=user_id)


def run_import(
    export_root: str,
    target_folder: str = DEFAULT_TARGET_FOLDER,
    *,
    dry_run: bool = False,
    user_id: int | None = 1,
) -> dict:
    """Execute the import plan; return ``{created, updated, skipped, failed, warnings[]}``.

    ``export_root`` must already be a confined, existing directory (the router
    resolves it via ``normalize_source_path`` + ``resolve_confined_source_path``).
    Per-file failures never abort the run — they land in ``failed``/``warnings``.
    """
    report: dict[str, list] = {"created": [], "updated": [], "skipped": [], "failed": [], "warnings": []}
    vault_root = get_effective_vault_path(user_id)
    if not vault_root:
        report["warnings"].append("vault path is not configured")
        return report

    plan = scan_export(export_root, target_folder, user_id)
    report["warnings"].extend(plan.warnings)

    for entry in plan.entries:
        resolved = _resolve_target(vault_root, entry.target_rel, user_id)
        if resolved is None:
            report["skipped"].append(entry.target_rel)
            report["warnings"].append(f"skipped {entry.target_rel}: target resolves outside vault confinement")
            continue

        if entry.kind == "csv":
            # handle_csv reads the file itself so a parse/decode failure
            # degrades to skipped + warning rather than a hard failure.
            db_name = entry.target_rel.rsplit("/", 1)[-1].removesuffix(" — index.md")
            rendered = handle_csv(entry.source_abs, db_name)
            if rendered is None:
                report["skipped"].append(entry.target_rel)
                report["warnings"].append(f"skipped {entry.source_rel}: csv could not be parsed")
                continue
            _emit_text(
                resolved, entry.target_rel, rendered, generated=True, dry_run=dry_run, report=report, user_id=user_id
            )
            continue

        try:
            if entry.kind == "attachment":
                with open(entry.source_abs, "rb") as f:
                    data = f.read()
                _emit_bytes(resolved, entry.target_rel, data, dry_run=dry_run, report=report)
                continue

            with open(entry.source_abs, encoding="utf-8") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError):
            logger.warning("Import read failed: %s", entry.source_abs, exc_info=True)
            report["failed"].append(entry.target_rel)
            continue

        converted = convert_callouts(text)
        converted = convert_unknown_blocks(converted)
        converted = rewrite_links(converted, entry.source_rel, plan.link_map, report["warnings"])
        _emit_text(
            resolved, entry.target_rel, converted, generated=False, dry_run=dry_run, report=report, user_id=user_id
        )

    return report


# ── Zip upload staging (#2527) ───────────────────────────────────────────


class UnsafeZipEntryError(ValueError):
    """A member of an uploaded export zip is unsafe to extract (#2527).

    The router maps this to a 400 — one unsafe member aborts the whole
    upload; a partially-extracted tree is never imported.
    """


# Bounds for decompression-bomb damage: the compressed upload is already
# capped by ``upload_max_file_bytes``, but a crafted zip can expand orders of
# magnitude beyond it. These caps bound disk usage and extraction time.
MAX_ZIP_ENTRIES = 20_000
MAX_ZIP_EXPANDED_BYTES = 256 * 1024 * 1024  # 256 MB total uncompressed

_EXTRACT_CHUNK_BYTES = 256 * 1024
_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


def _safe_zip_relpath(name: str) -> str | None:
    """Normalize a zip member name to a safe relative POSIX path, or ``None``.

    Rejects absolute paths (``/x``, ``C:/x``, ``\\\\host\\x``), ``..``
    traversal (zip-slip) and NUL bytes — the checks run on a canonicalized
    name so encoded or backslashed variants cannot slip through. Members
    resolving to nothing (``.``, ``/``) are also rejected.
    """
    if not name or "\x00" in name:
        return None
    # ZIP spec separators are '/', but hostile archives use '\\' and UNC
    # prefixes — normalize before the segment checks.
    clean = name.replace("\\", "/")
    if clean.startswith("/") or _DRIVE_PREFIX.match(clean):
        return None
    parts = [p for p in clean.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def _zip_entry_kind(info: zipfile.ZipInfo) -> str:
    """Classify a zip member as ``file``/``dir``/``other``.

    UNIX-created zips record the mode in the high word of ``external_attr``;
    Windows tools leave it 0, and ``zipfile.writestr`` stores permissions
    only (``0o600``) with no ``S_IFMT`` type bits — so an empty/absent type
    field means a regular file, not "unknown". Only members whose type bits
    explicitly say link/fifo/device/socket are ``other`` and rejected.
    """
    mode = (info.external_attr >> 16) & 0xFFFF
    file_type = stat.S_IFMT(mode)
    if file_type == stat.S_IFDIR or (file_type == 0 and info.is_dir()):
        return "dir"
    if file_type in (0, stat.S_IFREG):
        return "file"
    # Symlinks, fifos, devices, sockets — never extractable.
    return "other"


def extract_export_zip(zip_path: str, dest_dir: str) -> str:
    """Extract a Notion-export zip into ``dest_dir``; return the export root.

    Two passes over the member table: the first validates every entry *name*
    and type before a single byte hits disk (zip-slip: absolute paths,
    ``..`` segments, symlinks and other non-regular members all abort the
    upload via :class:`UnsafeZipEntryError`), the second streams each file
    out while counting real expanded bytes against ``MAX_ZIP_EXPANDED_BYTES``.

    The return value is the directory to feed ``run_import``: when the
    archive holds a single top-level folder (a real "Markdown & CSV" export
    wraps everything in ``Export-<uuid>/``) that folder is returned so pages
    land at the target root instead of under a synthetic ``Export-*``
    segment. ``dest_dir`` must already exist and be empty.
    """
    try:
        archive = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise UnsafeZipEntryError("uploaded file is not a valid zip archive") from exc

    dest_real = os.path.realpath(dest_dir)
    with archive:
        infos = archive.infolist()
        if not infos:
            raise UnsafeZipEntryError("zip archive is empty")
        if len(infos) > MAX_ZIP_ENTRIES:
            raise UnsafeZipEntryError(f"zip archive has too many entries (max {MAX_ZIP_ENTRIES})")

        plan: list[tuple[zipfile.ZipInfo, str, str]] = []
        for info in infos:
            kind = _zip_entry_kind(info)
            if kind == "other":
                raise UnsafeZipEntryError(f"unsafe zip entry type (link or special file): {info.filename!r}")
            rel = _safe_zip_relpath(info.filename)
            if rel is None:
                raise UnsafeZipEntryError(f"unsafe zip entry path: {info.filename!r}")
            plan.append((info, rel, kind))

        expanded = 0
        for info, rel, kind in plan:
            target = os.path.join(dest_real, *rel.split("/"))
            # realpath confinement: a member must never write outside the
            # staging dir even if an earlier member created surprising
            # structure (zip member order is arbitrary).
            if os.path.commonpath((dest_real, os.path.realpath(target))) != dest_real:
                raise UnsafeZipEntryError(f"unsafe zip entry path: {info.filename!r}")
            if kind == "dir":
                os.makedirs(target, exist_ok=True)
                continue
            parent = os.path.dirname(target)
            try:
                os.makedirs(parent, exist_ok=True)
            except OSError as exc:
                # e.g. a file member colliding with a dir segment of another
                raise UnsafeZipEntryError(f"zip entry conflicts with another member: {info.filename!r}") from exc
            try:
                out_fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            except FileExistsError as exc:
                raise UnsafeZipEntryError(f"duplicate zip entry: {info.filename!r}") from exc
            except OSError as exc:
                raise UnsafeZipEntryError(f"zip entry conflicts with another member: {info.filename!r}") from exc
            with archive.open(info) as src, os.fdopen(out_fd, "wb") as dst:
                # Stream + count actual expanded bytes: the declared
                # file_size in the header is attacker-controlled.
                while chunk := src.read(_EXTRACT_CHUNK_BYTES):
                    expanded += len(chunk)
                    if expanded > MAX_ZIP_EXPANDED_BYTES:
                        raise UnsafeZipEntryError("zip archive expands beyond the size limit")
                    dst.write(chunk)

    # A real Notion export wraps its content in a single ``Export-<uuid>/``
    # root — descend into it so pages land directly under the target folder.
    children = [c for c in os.listdir(dest_dir) if c != "__MACOSX"]
    if len(children) == 1:
        only = os.path.join(dest_dir, children[0])
        if os.path.isdir(only):
            return only
    return dest_dir
