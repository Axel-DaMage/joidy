"""Canonical ``source_path`` domain for notes (issue #1099).

The frontend builds note source paths from the vault path it sees on
``GET /config`` — the *host* vault path stored in ``.env`` (e.g.
``/home/user/MyVault``). Inside the containers the same vault is
mounted at ``/vault`` and ``JOIDY_VAULT_PATH`` is overridden to ``/vault``.

Historically those two domains coexisted in ``notes.source_path``: notes
created from the UI kept host paths (so ``write_to_vault`` silently skipped
them and ``GET /notes?source_path=/vault/...`` from the watcher never
matched), while vault watcher imports stored ``/vault`` paths. The frontend
note tree (``lib/utils/fileTree.ts``) already assumes the ``/vault`` domain
(it strips a leading ``/vault/`` to group folders).

This module is also the single confinement boundary for every filesystem
access driven by a note's ``source_path`` (#1287, #1314):
``resolve_confined_source_path`` decides whether a stored path may be read
from or written to, and the notes router uses the same function to reject
unsafe client-supplied paths with a generic ``400``.

Per-user vault roots (#2595): the bind mount itself is immutable (#784), so
tenancy is expressed as a *directory layout* inside the single mount — the
bootstrap owner (``user_id == 1``) keeps the mount root exactly as before,
and every other user is confined to ``{mount}/.users/{user_id}``. The
``.users`` container is a hidden segment: it is invisible to the bootstrap
vault's confinement (hidden segments are refused), folder listings, the
watcher's own import filter, and Obsidian — while ``open_confined_vault_file``
walks it explicitly with ``O_NOFOLLOW`` so a symlinked tenancy container
fails closed instead of redirecting a user's writes outside the mount.
"""

import contextlib
import os
import posixpath
import re
import stat
from typing import IO, Literal, overload

from config import settings
from services.env_file import read_env

# A Windows-style absolute path (``C:/vault/x.md``) must never be treated as
# vault-relative — anchoring it under the vault would silently fabricate a
# ``/vault/C:/...`` target.
_DRIVE_ABSOLUTE = re.compile(r"^[A-Za-z]:/")

# Bootstrap owner (#2591): every pre-multi-user row and the legacy
# single-user vault layout belong to this user — their root is the mount
# itself so nothing about user_id=1 behaviour changes.
BOOTSTRAP_USER_ID = 1

# Hidden tenancy container inside the single vault bind mount (#2595).
# Non-bootstrap users are confined to ``{mount}/.users/{user_id}`` — kept
# hidden so the bootstrap user's confinement (hidden-segment denylist),
# folder trees and watcher imports never see sibling roots.
PER_USER_VAULT_DIRNAME = ".users"

# ``vault_git_link``/``vault_git_sync_state`` vault_id for the bootstrap
# vault (#768) — kept as the DEFAULT_VAULT_ID literal used since #768.
DEFAULT_VAULT_ID = "default"

_USER_VAULT_ID_RE = re.compile(r"^user:([0-9]+)$")


def user_vault_subdir(user_id: int | None) -> str | None:
    """Vault-relative tenancy subdir for ``user_id``, or ``None`` for the
    bootstrap owner (whose root is the mount itself)."""
    try:
        uid = int(user_id) if user_id is not None else BOOTSTRAP_USER_ID
    except (TypeError, ValueError):
        uid = BOOTSTRAP_USER_ID
    if uid <= BOOTSTRAP_USER_ID:
        return None
    return f"{PER_USER_VAULT_DIRNAME}/{uid}"


def vault_id_for_user(user_id: int | None) -> str:
    """Stable ``vault_id`` key for a user's vault: ``default`` for the
    bootstrap owner, ``user:{id}`` for everyone else (#2595)."""
    subdir = user_vault_subdir(user_id)
    if subdir is None or user_id is None:
        return DEFAULT_VAULT_ID
    return f"user:{int(user_id)}"


def user_id_for_vault_id(vault_id: str | None) -> int:
    """Inverse of :func:`vault_id_for_user`: ``default`` → ``1``,
    ``user:{id}`` → ``id``. Unknown shapes map to the bootstrap owner."""
    match = _USER_VAULT_ID_RE.match(vault_id or "")
    if match:
        return int(match.group(1))
    return BOOTSTRAP_USER_ID


def _clean_separators(path: str) -> str:
    """Normalize backslashes so Windows-style host paths can match."""
    return path.replace("\\", "/")


def _strip_root(path: str, root: str) -> str | None:
    """Return ``path`` relative to ``root`` (edge-safe), or ``None``."""
    root = _clean_separators(root).rstrip("/")
    path = _clean_separators(path)
    if path == root:
        return ""
    prefix = root + "/"
    if not path.startswith(prefix):
        return None
    rel = path[len(prefix) :]
    # Reject traversal — the service layer must never tolerate a source path
    # that escapes the vault (write_to_vault would happily follow it).
    if any(part == ".." for part in rel.split("/")):
        return None
    return rel


def get_effective_vault_path(user_id: int | None = 1) -> str:
    """The vault path valid *inside* this process for ``user_id``.

    Bootstrap owner (``user_id == 1``): the mount root, unchanged. Any other
    user: ``{mount}/.users/{user_id}`` (#2595) — derived deterministically so
    no database/config row can reroute one user's vault into another's.
    """
    base = _clean_separators(settings.vault_path or "")
    subdir = user_vault_subdir(user_id)
    if base and subdir:
        return f"{base.rstrip('/')}/{subdir}"
    return base


def _mount_root() -> str:
    """The real path of the shared bind mount (the outermost boundary)."""
    return os.path.realpath(_clean_separators(settings.vault_path or ""))


def _vault_roots(user_id: int | None = 1) -> list[str]:
    """Candidate roots a client-side path may use for the same vault.

    The container value first (already canonical), then the host-side path
    from the persisted ``.env`` — the domain the settings UI and frontend
    operate in. For a non-bootstrap user both roots carry the ``.users/{id}``
    tenancy suffix (#2595): a path in the shared mount's own domain
    (``/vault/...``) never maps onto a non-bootstrap user's root.
    """
    roots: list[str] = []
    effective = get_effective_vault_path(user_id)
    if effective:
        roots.append(effective)
    subdir = user_vault_subdir(user_id)
    try:
        env = read_env()
        # JOIDY_VAULT_PATH is canonical; OBSIDIAN_VAULT_PATH is the deprecated
        # fallback name existing .env files still carry (#2492).
        persisted = _clean_separators(env.get("JOIDY_VAULT_PATH") or env.get("OBSIDIAN_VAULT_PATH", ""))
    except Exception:
        persisted = ""
    if persisted and subdir:
        persisted = f"{persisted.rstrip('/')}/{subdir}"
    if persisted and persisted not in roots:
        roots.append(persisted)
    return roots


def normalize_source_path(path: str | None, user_id: int | None = 1) -> str | None:
    """Rewrite a note source path onto the effective (container) vault domain.

    ``/home/user/Vault/Daily/2025-01-01.md`` with ``JOIDY_VAULT_PATH=/vault``
    in the container becomes ``/vault/Daily/2025-01-01.md``. Paths already in
    the effective domain are returned as-is. Vault-relative paths
    (``Daily/note.md`` — what the file-tree move UI and some webhook clients
    send) are anchored under the effective root. Unknown absolute roots pass
    through unchanged, including traversals under a known root (``..`` is
    never re-anchored inside the vault — confinement refuses any path that
    resolves outside the effective root).

    ``user_id`` selects the tenancy root (#2595): for a non-bootstrap user
    the anchors are ``{mount}/.users/{id}`` and its persisted host twin, so
    a host- or container-domain path outside *their* root stays foreign and
    fails confinement downstream.
    """
    if not path or not path.strip():
        return None
    clean = _clean_separators(path.strip())
    effective = get_effective_vault_path(user_id)
    if not effective:
        return clean
    for root in _vault_roots(user_id):
        rel = _strip_root(clean, root)
        if rel is None:
            continue
        return f"{effective}/{rel}" if rel else effective
    if not clean.startswith("/") and not _DRIVE_ABSOLUTE.match(clean):
        # Relative path: interpret it as vault-relative and collapse any
        # interior ``.``/``..`` segments onto the canonical domain. Escapes
        # land outside the vault root and are refused downstream by
        # resolve_confined_source_path.
        return posixpath.normpath(f"{effective}/{clean}")
    return clean


def resolve_confined_source_path(
    path: str | None,
    *,
    require_markdown: bool = True,
    user_id: int | None = 1,
) -> str | None:
    """Resolve ``path`` to a real filesystem path strictly inside the vault.

    Returns the canonical (symlink-resolved) absolute path when it is safe to
    use, or ``None`` when the path must not be touched:

    - no vault is configured, or ``path`` is empty;
    - the realpath escapes the effective vault root — prefix confusion
      (``/vault_evil/x`` for vault ``/vault``), traversal, or a symlink
      planted inside the vault pointing outside (#1287);
    - the path is the vault root itself rather than a file inside it;
    - a path component is hidden (leading ``.`` — covers ``.obsidian``,
      ``.git``, dot-files — and, for the bootstrap user, the ``.users``
      tenancy container, #2595);
    - ``require_markdown`` is set and the filename does not end in ``.md``.

    For a non-bootstrap user the confinement root is ``{mount}/.users/{id}``;
    its realpath must itself stay inside the real mount root — a symlinked
    ``.users`` container resolves outside and fails closed instead of
    borrowing a foreign filesystem location as the user's vault.

    Both the vault root and the candidate are compared via
    ``os.path.realpath`` + ``os.path.commonpath`` — never a raw
    ``startswith`` prefix check.
    """
    effective = get_effective_vault_path(user_id)
    if not effective or not path or not str(path).strip():
        return None
    try:
        vault_real = os.path.realpath(effective)
        if user_vault_subdir(user_id) is not None:
            # The tenancy root itself must live inside the real mount —
            # realpath() follows a symlinked .users/<id> chain, so an escape
            # is caught before any candidate check runs.
            mount_real = _mount_root()
            if os.path.commonpath((mount_real, vault_real)) != mount_real or vault_real == mount_real:
                return None
        resolved = os.path.realpath(_clean_separators(str(path).strip()))
        if os.path.commonpath((vault_real, resolved)) != vault_real:
            return None
        rel = os.path.relpath(resolved, vault_real)
    except (OSError, ValueError):
        return None
    parts = [p for p in rel.split(os.sep) if p not in ("", ".")]
    if not parts:
        return None
    if any(p == ".." or p.startswith(".") for p in parts):
        return None
    if require_markdown and not resolved.lower().endswith(".md"):
        return None
    return resolved


@overload
def open_confined_vault_file(
    resolved_path: str,
    mode: Literal["r", "w"] = "r",
    *,
    create_parents: bool = False,
    user_id: int | None = 1,
) -> IO[str]: ...


@overload
def open_confined_vault_file(
    resolved_path: str,
    mode: Literal["rb", "wb"],
    *,
    create_parents: bool = False,
    user_id: int | None = 1,
) -> IO[bytes]: ...


def open_confined_vault_file(
    resolved_path: str,
    mode: Literal["r", "w", "rb", "wb"] = "r",
    *,
    create_parents: bool = False,
    user_id: int | None = 1,
) -> IO[str] | IO[bytes]:
    """Open a resolved vault path via ``dir_fd`` traversal with ``O_NOFOLLOW`` (#2148).

    Closes the symlink TOCTOU window between ``resolve_confined_source_path``
    and ``open()``: every directory segment from the vault root down to the
    leaf file is opened relative to its parent directory descriptor with
    ``O_NOFOLLOW``, so a symlink swapped in after confinement validation
    triggers ``ELOOP`` instead of redirecting the read/write outside the vault.

    Legitimate symlinks *inside* the vault still work because
    ``resolve_confined_source_path`` returns the ``realpath`` target, whose
    components relative to ``vault_real`` are regular directories and files.

    For a non-bootstrap user the traversal anchors at the *mount* root and
    walks the tenancy prefix ``.users/{id}`` like any other segment (#2595):
    a symlinked ``.users`` or ``{id}`` directory hits ``ELOOP`` — the tenancy
    boundary can never be swapped out from under an in-flight open.
    ``create_parents`` also materializes ``.users/{id}`` itself, so a user's
    root is provisioned on first write without a setup step.

    ``"rb"``/``"wb"`` open the file in binary mode (no text decoding) — used
    by vault-native attachments, which are never UTF-8 text (#2495).
    """
    effective = get_effective_vault_path(user_id)
    if not effective:
        raise PermissionError("Vault path is not configured")

    subdir = user_vault_subdir(user_id)
    mount_real = _mount_root() if subdir else None
    vault_real = os.path.realpath(effective)
    normalized = os.path.normpath(resolved_path)
    vault_prefix = vault_real.rstrip(os.sep) + os.sep
    if os.path.commonpath((vault_real, normalized)) != vault_real or not normalized.startswith(vault_prefix):
        raise PermissionError("Path escapes vault root")

    rel = os.path.relpath(normalized, vault_real)
    parts = [p for p in rel.split(os.sep) if p not in ("", ".")]
    if not parts or any(p == ".." or p.startswith(".") for p in parts):
        raise PermissionError("Invalid confined vault path")

    if subdir is not None:
        # The tenancy root's own realpath must sit inside the real mount —
        # a symlinked ``.users`` chain resolves outside and fails closed.
        if mount_real is None or os.path.commonpath((mount_real, vault_real)) != mount_real:
            raise PermissionError("Tenancy root escapes the vault mount")
        # Anchor the walk at the mount root so the tenancy prefix segments
        # get the same O_NOFOLLOW traversal as user content.
        anchor = mount_real
        open_parts = [*subdir.split("/"), *parts]
    else:
        anchor = vault_real
        open_parts = parts

    o_nofollow = getattr(os, "O_NOFOLLOW", 0)
    o_directory = getattr(os, "O_DIRECTORY", 0)
    # Prefer O_PATH on Linux so execute-only (searchable, non-listable) parent
    # directories can still be traversed as dir_fd while O_DIRECTORY|O_NOFOLLOW
    # continues to reject symlinked segments.
    o_path = getattr(os, "O_PATH", 0)
    dir_base = o_path if o_path else os.O_RDONLY
    root_flags = dir_base | o_directory
    dir_flags = dir_base | o_directory | o_nofollow

    cur_fd = os.open(anchor, root_flags)
    try:
        for segment in open_parts[:-1]:
            if create_parents:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(segment, dir_fd=cur_fd)
            next_fd = os.open(segment, dir_flags, dir_fd=cur_fd)
            os.close(cur_fd)
            cur_fd = next_fd

        leaf = open_parts[-1]
        if mode in ("r", "rb"):
            file_flags = os.O_RDONLY | o_nofollow
        elif mode in ("w", "wb"):
            file_flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | o_nofollow
        else:
            raise ValueError(f"Unsupported mode: {mode}")

        file_fd = os.open(leaf, file_flags, 0o666, dir_fd=cur_fd)
    finally:
        os.close(cur_fd)

    try:
        if not stat.S_ISREG(os.fstat(file_fd).st_mode):
            raise PermissionError("Confined vault target is not a regular file")
        if "b" in mode:
            return os.fdopen(file_fd, mode)
        return os.fdopen(file_fd, mode, encoding="utf-8")
    except BaseException:
        os.close(file_fd)
        raise
