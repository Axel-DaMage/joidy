"""
Joidy Vault Writer — writes Joidy-owned files into configurable managed folders
inside the vault.

Generated machine-owned files are marked with ``joidy_generated: true`` so the
vault watcher never re-imports them. User-editable managed files (notably goal
files) keep the pre-existing ``joidy_managed: true`` marker and continue to
sync normally.
"""

import json
import logging
import os
import re
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from config import settings
from models.gamification import StreakRecord, UserStats
from models.goal import Goal
from models.note import NoteTag, Tag
from models.skill import Skill
from services.locale_service import get_user_locale
from services.timezone_utils import get_logical_today
from services.vault_paths import get_effective_vault_path, normalize_source_path, resolve_confined_source_path
from sqlalchemy.orm import Session

GENERATED_HEADER = "joidy_generated: true"
MANAGED_HEADER = "joidy_managed: true"
# Backwards-compatible name used by tests and older callers; this is now only
# the default, not a hard-coded location.
OBJECTIVES_DIR = "Objetivos"
DAILY_DIR = "Diario"
SKILLS_DIR = "Habilidades"
logger = logging.getLogger(__name__)

# Daily-note date format presets (#2482). ``daily_notes_date_format`` only
# accepts these keys — each maps to a *fixed* strftime pair, so user input
# can never inject raw format codes. ``filename`` patterns are
# filesystem-safe (never "/"); ``title`` patterns render inside the note's
# H1. The default preset keeps the long English H1 for backwards
# compatibility; the frontmatter ``date:`` always stays ISO.
DAILY_NOTE_DATE_FORMATS: dict[str, dict[str, str]] = {
    "YYYY-MM-DD": {"filename": "%Y-%m-%d", "title": "%B %d, %Y"},
    "DD-MM-YYYY": {"filename": "%d-%m-%Y", "title": "%d-%m-%Y"},
    "MM-DD-YYYY": {"filename": "%m-%d-%Y", "title": "%m-%d-%Y"},
    "DD/MM/YYYY": {"filename": "%d-%m-%Y", "title": "%d/%m/%Y"},
    "YYYYMMDD": {"filename": "%Y%m%d", "title": "%Y%m%d"},
}
DEFAULT_DAILY_NOTE_DATE_FORMAT = "YYYY-MM-DD"


def daily_note_date_patterns() -> tuple[str, str]:
    """Resolved ``(filename, title)`` strftime pair for the configured preset.

    Unknown persisted values fall back to the default preset — the same
    safe-default policy as ``validate_managed_folder`` — with a warning so a
    typo'd ``.env`` never silently renames files.
    """
    fmt = (settings.daily_notes_date_format or "").strip()
    preset = DAILY_NOTE_DATE_FORMATS.get(fmt)
    if preset is None:
        if fmt:
            logger.warning(
                "Invalid daily_notes_date_format %r — falling back to %r",
                fmt,
                DEFAULT_DAILY_NOTE_DATE_FORMAT,
            )
        preset = DAILY_NOTE_DATE_FORMATS[DEFAULT_DAILY_NOTE_DATE_FORMAT]
    return preset["filename"], preset["title"]


# Batch bound for the bulk vault-write endpoints (#2275): ``write_objectives``
# and ``write_skills`` used to hydrate whole tables and run one file write
# per row on the request path. Rows beyond the cap are picked up by the next
# scheduled/triggered write.
_VAULT_WRITE_BATCH_LIMIT = 500

# Generated-file copy follows the user's UI locale at write time (#2571) —
# ``es`` is the historical hardcoded text. Resolved per write via
# ``get_user_locale(db, user_id)``; already-written files are not re-localized.
_VAULT_STRINGS: dict[str, dict[str, str]] = {
    "es": {
        "goal_unavailable": "- Objetivo #{goal_id} (no disponible)",
        "goal_ref": "Objetivo #{goal_id}",
        "no_primary": "- (sin objetivo principal)",
        "no_secondary": "- (sin secundarios)",
        "all_day": "todo el día",
        "no_light_tasks": "- (sin tareas ligeras)",
        "no_blocks": "- (sin bloques agendados)",
        "not_recorded": "sin registrar",
        "sec_status": "### Estado",
        "mood": "- Ánimo: **{value}**",
        "energy": "- Energía: **{value}**",
        "sec_primary": "### Objetivo principal",
        "sec_secondary": "### Secundarios",
        "sec_light": "### Tareas ligeras",
        "sec_blocks": "### Bloques de tiempo",
        "startup_pending": "Startup aún no iniciado.",
        "startup_skipped": "Startup marcado como omitido; puede completarse más tarde hoy.",
        "startup_in_progress": "Startup en curso.",
        "plan_goals_done": "- Objetivos del plan completados: **{done}/{total}**",
        "no_plan": "- Sin plan registrado todavía",
        "pomodoros": "- Pomodoros completados: **{count}**",
        "focus_minutes": "- Minutos de foco: **{minutes}**",
        "sec_completed": "### Completados",
        "close_label": "- Cierre: **{mode}**",
        "close_manual": "manual",
        "close_auto": "automático",
        "day_xp": "- XP del día: **{xp}**",
        "retro": "- Retrospectiva: {line}",
        "sec_done": "### Hechos",
        "sec_carried": "### Arrastrados",
        "sec_dropped": "### Descartados",
        "day_open": "- Día abierto — el resultado se sella al cerrar el día.",
        "xp_earned": "- XP ganado: **{xp}**",
        "streak": "- Racha: **{days} días**",
        "xp_total": "- XP total: **{xp}**",
        "sec_notes_today": "### Notas creadas hoy",
        "sec_top_tags": "### Tags más activos esta semana",
        "no_notes_today": "- (ninguna nota creada hoy)",
        "no_week_activity": "- (sin actividad esta semana)",
        "none": "- (ninguno)",
        "notes_fraction": " ({count}/{target} notas)",
        "skill_notes": "{count} notas",
        "no_skills": "Sin habilidades aún. Crea notas y agrega tags para comenzar.",
        "skills_title": "Árbol de Habilidades",
        "sec_plan": "## Plan",
        "sec_progress": "## Progreso",
        "sec_activity": "## Actividad de hoy",
        "sec_result": "## Resultado",
    },
    "en": {
        "goal_unavailable": "- Goal #{goal_id} (unavailable)",
        "goal_ref": "Goal #{goal_id}",
        "no_primary": "- (no primary objective)",
        "no_secondary": "- (no secondary goals)",
        "all_day": "all day",
        "no_light_tasks": "- (no light tasks)",
        "no_blocks": "- (no scheduled blocks)",
        "not_recorded": "not recorded",
        "sec_status": "### Status",
        "mood": "- Mood: **{value}**",
        "energy": "- Energy: **{value}**",
        "sec_primary": "### Primary objective",
        "sec_secondary": "### Secondary goals",
        "sec_light": "### Light tasks",
        "sec_blocks": "### Time blocks",
        "startup_pending": "Startup not started yet.",
        "startup_skipped": "Startup marked as skipped; it can still be completed later today.",
        "startup_in_progress": "Startup in progress.",
        "plan_goals_done": "- Planned goals completed: **{done}/{total}**",
        "no_plan": "- No plan recorded yet",
        "pomodoros": "- Pomodoros completed: **{count}**",
        "focus_minutes": "- Focus minutes: **{minutes}**",
        "sec_completed": "### Completed",
        "close_label": "- Close: **{mode}**",
        "close_manual": "manual",
        "close_auto": "automatic",
        "day_xp": "- Day XP: **{xp}**",
        "retro": "- Retrospective: {line}",
        "sec_done": "### Done",
        "sec_carried": "### Carried over",
        "sec_dropped": "### Dropped",
        "day_open": "- Day still open — the result is sealed when the day is closed.",
        "xp_earned": "- XP earned: **{xp}**",
        "streak": "- Streak: **{days} days**",
        "xp_total": "- Total XP: **{xp}**",
        "sec_notes_today": "### Notes created today",
        "sec_top_tags": "### Most active tags this week",
        "no_notes_today": "- (no notes created today)",
        "no_week_activity": "- (no activity this week)",
        "none": "- (none)",
        "notes_fraction": " ({count}/{target} notes)",
        "skill_notes": "{count} notes",
        "no_skills": "No skills yet. Create notes and add tags to get started.",
        "skills_title": "Skill Tree",
        "sec_plan": "## Plan",
        "sec_progress": "## Progress",
        "sec_activity": "## Today's activity",
        "sec_result": "## Result",
    },
}

# Skill level names — same per-locale treatment as the vault strings.
_LEVEL_NAMES: dict[str, dict[str, str]] = {
    "es": {"apprentice": "Aprendiz", "journeyman": "Oficial", "expert": "Experto", "master": "Maestro"},
    "en": {"apprentice": "Apprentice", "journeyman": "Journeyman", "expert": "Expert", "master": "Master"},
}


def _vs(locale: str) -> dict[str, str]:
    """Vault string catalog for ``locale`` (already normalized)."""
    return _VAULT_STRINGS.get(locale, _VAULT_STRINGS["es"])


_INVALID_FOLDER_CHARS = re.compile(r'[\\/:*?"<>|]')
_DRIVE_ABSOLUTE = re.compile(r"^[A-Za-z]:[/\\]")
_SECTION_BEGIN = re.compile(r"^<!-- joidy:begin id=([a-z0-9_-]+) -->$")
_SECTION_END = "<!-- joidy:end -->"


def _serialize_value(value: Any) -> Any:
    """Serialize a metadata value for frontmatter.

    SQLAlchemy enums render as ``GoalTemporality.DAILY`` via f-strings; write
    the plain enum value (``DAILY``) instead so files stay parseable.
    """
    import enum

    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def _normalize_enum_value(value: Any) -> Any:
    """Accept legacy frontmatter values like ``GoalTemporality.DAILY``
    (written before enum serialization was fixed) and return ``DAILY``."""
    if isinstance(value, str) and "." in value:
        return value.rsplit(".", 1)[-1]
    return value


def _frontmatter_scalar(value: Any) -> str:
    """Render ``value`` as a safe single-line frontmatter scalar.

    Values are written as raw ``key: value`` lines and parsed back with a
    naive per-line ``key.partition(":")`` split — a value containing a line
    break would smuggle extra keys into generated files (#1332). Collapse
    embedded newlines/CRs to spaces so one value always stays on one line.
    """
    return str(_serialize_value(value)).replace("\r", " ").replace("\n", " ")


def _frontmatter_key(key: Any) -> str | None:
    """Return ``key`` if it is a safe frontmatter key, else ``None``.

    Keys come from code-owned dicts, but a malformed one (``:`` or a line
    break) would corrupt or inject into the frontmatter block, so anything
    unusual is skipped rather than written (#1332).
    """
    k = str(key).strip()
    if not k or ":" in k or "\n" in k or "\r" in k:
        return None
    return k


def _parse_frontmatter_int(value: Any) -> int | None:
    """Best-effort ``int`` for frontmatter scalars ("12", 12, "None")."""
    if value is None or value == "None":
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def get_vault_path(user_id: int | None = 1) -> Path | None:
    """The vault root for ``user_id`` — the mount itself for the bootstrap
    owner, ``{mount}/.users/{id}`` otherwise (#2595)."""
    vault = get_effective_vault_path(user_id)
    if not vault:
        return None
    p = Path(vault)
    return p if p.exists() else None


def validate_managed_folder(value: str | None, default: str) -> str:
    """Validate a configurable vault-relative managed folder.

    Invalid persisted values never reach the filesystem: callers receive the
    safe default instead — loudly (#2481): a hand-edited ``.env`` that no
    longer resolves must surface in the logs, not silently reroute writes.
    Hidden segments stay forbidden even though generated files now live in
    the real vault.
    """
    clean = (value or "").strip() or default
    if clean.startswith(("/", "~")) or _DRIVE_ABSOLUTE.match(clean):
        logger.warning("Invalid managed vault folder %r — falling back to %r", value, default)
        return default
    parts = clean.split("/")
    if any(
        not part or part in (".", "..") or part.startswith(".") or len(part) > 255 or _INVALID_FOLDER_CHARS.search(part)
        for part in parts
    ):
        logger.warning("Invalid managed vault folder %r — falling back to %r", value, default)
        return default
    return clean


def _managed_dir(value: str | None, default: str, user_id: int | None = 1) -> Path | None:
    """Create and return a configured managed folder, confined to the vault."""
    vault = get_vault_path(user_id)
    if not vault:
        return None
    rel = validate_managed_folder(value, default)
    candidate = os.path.join(str(vault), rel)
    resolved = resolve_confined_source_path(candidate, require_markdown=False, user_id=user_id)
    if resolved is None:
        logger.warning("Refusing managed vault folder outside confinement: %s", rel)
        return None
    path = Path(resolved)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.warning("Could not create managed vault folder: %s", rel)
        return None
    return path


def get_daily_dir(user_id: int | None = 1) -> Path | None:
    return _managed_dir(settings.daily_notes_folder, DAILY_DIR, user_id)


def get_skills_dir(user_id: int | None = 1) -> Path | None:
    return _managed_dir(settings.vault_skills_folder, SKILLS_DIR, user_id)


def _atomic_write_text(path: Path, content: str) -> None:
    """Write ``content`` atomically so a crash never leaves a partial note."""
    # #2592 — note paths reaching here embed request data (goal ids from route
    # params, goal titles via ``slugify``). Normalize and verify the resolved
    # path stays under the effective vault root before any filesystem op —
    # the ``realpath`` + root-prefix check the path-injection rule documents.
    vault = get_vault_path()
    resolved = os.path.realpath(str(path))
    if vault is None or not resolved.startswith(os.path.realpath(vault) + os.sep):
        raise PermissionError(f"Refusing vault write outside confinement: {path}")
    path = Path(resolved)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            tmp.write(content)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _split_frontmatter(content: str) -> tuple[dict[str, str], str]:
    if not content.startswith("---"):
        return {}, content
    end = content.find("\n---", 3)
    if end == -1:
        return {}, content
    raw = content[3:end].strip()
    rest = content[end + 4 :].lstrip("\n")
    data: dict[str, str] = {}
    for line in raw.splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            data[key.strip()] = value.strip()
    return data, rest


def _is_generated_content(content: str) -> bool:
    fm, _ = _split_frontmatter(content)
    return fm.get("joidy_generated", "").lower() == "true" or fm.get("joidy_managed", "").lower() == "true"


def _extract_user_chunks(body: str) -> list[str]:
    """Return user text outside managed section markers, in original order."""
    chunks: list[str] = []
    outside: list[str] = []
    inside = False
    for line in body.splitlines():
        if _SECTION_BEGIN.match(line.strip()):
            if outside:
                chunk = "\n".join(outside).strip("\n")
                if chunk.strip():
                    chunks.append(chunk)
                outside = []
            inside = True
            continue
        if line.strip() == _SECTION_END:
            inside = False
            continue
        if not inside:
            outside.append(line)
    if outside:
        chunk = "\n".join(outside).strip("\n")
        if chunk.strip():
            chunks.append(chunk)
    # Drop the generated H1 from the preserved user chunks — it is regenerated.
    if chunks:
        lines = chunks[0].splitlines()
        if lines and lines[0].startswith("# "):
            lines = lines[1:]
            first = "\n".join(lines).strip("\n")
            if first.strip():
                chunks[0] = first
            else:
                chunks.pop(0)
    return chunks


def _render_generated_document(
    *,
    title: str,
    frontmatter: dict,
    sections: dict[str, str],
    existing: str | None,
) -> str:
    """Render a generated note while preserving user text outside markers.

    Joidy owns only the contents between ``joidy:begin``/``joidy:end`` markers.
    Unknown frontmatter keys and every body fragment outside those markers are
    carried forward; edits inside markers are regenerated by design.
    """
    existing_fm: dict[str, str] = {}
    user_chunks: list[str] = []
    if existing:
        existing_fm, existing_body = _split_frontmatter(existing)
        user_chunks = _extract_user_chunks(existing_body)
    controlled = {str(k) for k in frontmatter} | {"joidy_generated", "joidy_managed", "date"}
    merged_fm = {k: v for k, v in existing_fm.items() if k not in controlled}
    merged_fm.update(frontmatter)

    lines = ["---"]
    for key, value in merged_fm.items():
        safe_key = _frontmatter_key(key)
        if safe_key is not None:
            lines.append(f"{safe_key}: {_frontmatter_scalar(value)}")
    lines.extend(["---", "", f"# {title}", ""])
    for section_id, body in sections.items():
        lines.extend([f"<!-- joidy:begin id={section_id} -->", body.rstrip(), _SECTION_END, ""])
    if user_chunks:
        lines.extend(user_chunks)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _write_generated_note(path: Path, *, title: str, frontmatter: dict, sections: dict[str, str]) -> bool:
    """Collision-safe generated-note write. Never overwrites a user note."""
    existing = path.read_text(encoding="utf-8") if path.exists() else None
    if existing is not None and not _is_generated_content(existing):
        logger.warning("Skipping generated note collision with user file: %s", path)
        return False
    content = _render_generated_document(title=title, frontmatter=frontmatter, sections=sections, existing=existing)
    _atomic_write_text(path, content)
    return True


def get_objectives_dir(user_id: int | None = 1) -> Path | None:
    return _managed_dir(settings.vault_objectives_folder, OBJECTIVES_DIR, user_id)


def objectives_folder_name() -> str:
    """Validated vault-relative objectives folder (``Objetivos`` by default).

    Same resolution ``get_objectives_dir`` applies, minus the filesystem:
    path predicates must not create the directory as a side effect.
    """
    return validate_managed_folder(settings.vault_objectives_folder, OBJECTIVES_DIR)


def is_objectives_vault_path(source_path: str | None, user_id: int | None = 1) -> bool:
    """True when ``source_path`` points at or inside the objectives folder.

    The objectives folder is Joidy-managed territory: everything under it is
    a ``joidy_managed`` goal file owned by a ``Goal`` row, so a folder-prefix
    match alone is a safe predicate for keeping goal files out of the notes
    domain. The marker alone is NOT usable — daily notes carry
    ``joidy_managed`` too and live under ``daily_notes_folder`` — which is
    why the exclusion is folder-scoped, never marker-scoped.

    Documented tradeoff: a plain markdown a user drops into the objectives
    folder by hand (no ``joidy_managed`` marker) is also treated as
    goal-owned. The folder is reserved managed space — users must not file
    notes there (same rule ``validate_managed_folder`` documents for Joidy's
    own writers).

    Covers every stored ``source_path`` domain: canonical ``/vault/...``
    rows, legacy host paths (normalized onto the effective root first) and
    the bare ``/vault`` domain seen when the effective root lives elsewhere
    (host-side runs, the test suite's aliased vault).
    """
    if not source_path:
        return False
    normalized = normalize_source_path(source_path, user_id)
    if not normalized:
        return False
    rel: str | None = None
    effective = get_effective_vault_path(user_id).rstrip("/")
    if effective and normalized.startswith(effective + "/"):
        rel = normalized[len(effective) + 1 :]
    elif normalized.startswith("/vault/"):
        rel = normalized[len("/vault/") :]
    if not rel:
        return False
    folder = objectives_folder_name()
    return rel == folder or rel.startswith(folder + "/")


def read_goal_file(goal_id: int, user_id: int | None = 1) -> dict | None:
    obj_dir = get_objectives_dir(user_id)
    if not obj_dir:
        return None
    for f in sorted(obj_dir.glob(f"{goal_id}_*.md"), key=lambda p: _goal_file_sort_key(p, goal_id)):
        content = f.read_text(encoding="utf-8")
        return _parse_goal_content(content)
    return None


def _parse_goal_content(content: str) -> dict:
    lines = content.split("\n")
    frontmatter = {}
    body_lines = []
    in_frontmatter = False

    for line in lines:
        if line.strip() == "---":
            if not in_frontmatter:
                in_frontmatter = True
                continue
            else:
                in_frontmatter = False
                continue
        if in_frontmatter:
            if ":" in line:
                key, _, val = line.partition(":")
                frontmatter[key.strip()] = val.strip()
        else:
            body_lines.append(line)

    # The first real ``# Title`` heading wins: files written while a goal had
    # an empty title start the body with bare ``#`` lines (``slugify("")``
    # also produced the corrupt ``{id}_.md`` twin), so checking only
    # ``body_lines[0]`` misses the actual title several lines down.
    title = ""
    title_idx = 1
    for i, line in enumerate(body_lines):
        stripped = line.strip()
        if stripped.startswith("# ") and stripped[2:].strip():
            title = stripped[2:].strip()
            title_idx = i + 1
            break

    body = "\n".join(body_lines[title_idx:]).strip()

    return {
        "title": frontmatter.get("title", title),
        "content": body,
        **frontmatter,
    }


def goal_file_source_path(filepath: Path, user_id: int | None = 1) -> str:
    """Vault-relative ``source_path`` for a goal file under ``Objetivos/`` (#1583).

    The objectives folder is configurable and may be nested, so derive the
    stored domain from the vault root rather than assuming a top-level folder.
    Shared by ``write_goal_file``, ``restore_goals_from_vault`` and routers
    persisting the path of a file written via ``update_goal_file``.
    """
    vault = get_vault_path(user_id)
    if vault is not None:
        try:
            return str(filepath.relative_to(vault))
        except ValueError:
            # Tests and recovery tooling may pass an ad-hoc objectives dir
            # outside the currently configured vault; preserve the historical
            # parent-of-objectives fallback for that repair path.
            pass
    try:
        return str(filepath.relative_to(filepath.parents[1]))
    except (IndexError, ValueError):
        return filepath.name


def _goal_file_sort_key(filepath: Path, goal_id: int) -> tuple[bool, str]:
    """Canonical-first ordering for ``{goal_id}_*.md`` candidates.

    The corrupt empty-slug twin ``{goal_id}_.md`` (written when the goal had
    an empty title) always sorts last so slugged files win regardless of the
    arbitrary glob order.
    """
    return (filepath.stem == f"{goal_id}_", filepath.name)


def _remove_stale_goal_twin(obj_dir: Path, goal_id: int, keep: Path | None = None) -> None:
    """Delete the corrupt ``{goal_id}_.md`` twin when a canonical file exists.

    The twin is ``joidy_managed`` and would shadow the good file on the next
    vault restore, so it is safe to remove — but only after verifying the
    marker, since the frontmatter check is what proves Joidy owns the file.
    """
    stale = obj_dir / f"{goal_id}_.md"
    if stale == keep or not stale.is_file():
        return
    try:
        parsed = _parse_goal_content(stale.read_text(encoding="utf-8"))
    except Exception:
        return
    if str(parsed.get("joidy_managed", "")).lower() == "true":
        stale.unlink()


def update_goal_file(goal_id: int, title: str, content: str, metadata: dict, user_id: int | None = 1) -> Path | None:
    obj_dir = get_objectives_dir(user_id)
    if not obj_dir:
        return None

    matches = sorted(obj_dir.glob(f"{goal_id}_*.md"), key=lambda f: _goal_file_sort_key(f, goal_id))
    filepath = matches[0] if matches else None

    if not filepath:
        s = slugify(title)
        filepath = obj_dir / f"{goal_id}_{s}.md"

    meta = {k: v for k, v in metadata.items() if v is not None}
    meta["goal_id"] = goal_id
    meta["joidy_managed"] = True

    content_lines = ["---"]
    for k, v in meta.items():
        key = _frontmatter_key(k)
        if key is not None:
            content_lines.append(f"{key}: {_frontmatter_scalar(v)}")
    content_lines.append("---\n")
    content_lines.append(f"# {title}\n")
    if content:
        content_lines.append(f"\n{content}\n")

    _atomic_write_text(filepath, "\n".join(content_lines))
    _remove_stale_goal_twin(obj_dir, goal_id, keep=filepath)
    return filepath


def delete_goal_file(goal_id: int, user_id: int | None = 1) -> bool:
    obj_dir = get_objectives_dir(user_id)
    if not obj_dir:
        return False

    matches = sorted(obj_dir.glob(f"{goal_id}_*.md"), key=lambda f: _goal_file_sort_key(f, goal_id))
    if not matches:
        return False

    # Delete the canonical file first, then any managed duplicates: leaving a
    # stray ``joidy_managed`` twin behind would resurrect the goal on the next
    # vault restore.
    matches[0].unlink()
    for f in matches[1:]:
        try:
            parsed = _parse_goal_content(f.read_text(encoding="utf-8"))
        except Exception:
            logger.warning("Skipping unreadable duplicate goal file: %s", f, exc_info=True)
            continue
        if str(parsed.get("joidy_managed", "")).lower() == "true":
            f.unlink()
    return True


def _goal_candidate_score(filepath: Path, parsed: dict, goal_id: int) -> tuple:
    """Rank duplicate files sharing one goal_id; the higher tuple wins.

    A non-empty parsed title is the dominant signal — the corrupt ``{id}_.md``
    twin has none — then a slugged filename beats the empty-slug twin, then
    richer frontmatter (e.g. ``note_id`` present) breaks remaining ties. Equal
    scores keep the first file in sorted order, so ranking is deterministic.
    """
    return (bool(parsed.get("title")), filepath.stem != f"{goal_id}_", len(parsed))


def restore_goals_from_vault(db: Session, user_id: int | None = 1) -> dict:
    """Scan Objetivos/ for joidy_managed files and restore missing goals to DB (#504).

    Only restores goals whose goal_id is not already in the database, preserving
    original IDs and all frontmatter fields. Returns a summary dict.
    """
    obj_dir = get_objectives_dir(user_id)
    if not obj_dir:
        return {"status": "no_vault", "restored": 0, "skipped": 0}

    restored = 0
    skipped = 0
    failed = 0
    # (goal_id, parsed frontmatter) for restored goals — the FK pass below
    # re-applies note_id/tag_id/parent_id after all goals exist.
    pending_refs: list[tuple[int, dict]] = []

    # Dedupe by goal_id first: a goal once synced with an empty title left a
    # corrupt ``{id}_.md`` twin next to the canonical ``{id}_<slug>.md``, and
    # the corrupt file sorts first — first-sorted wins would restore empty
    # titles and shadow the good file.
    candidates: dict[int, tuple[tuple, Path, dict]] = {}
    for f in sorted(obj_dir.glob("*.md")):
        try:
            content = f.read_text(encoding="utf-8")
            parsed = _parse_goal_content(content)
        except Exception:
            # Per-file isolation: one unreadable or non-UTF-8 file must not
            # abort the whole restore — count it and keep going (#2351).
            logger.warning("Skipping unreadable goal vault file: %s", f, exc_info=True)
            failed += 1
            continue

        if not parsed.get("joidy_managed"):
            continue

        goal_id_str = parsed.get("goal_id")
        if not goal_id_str:
            continue

        try:
            goal_id = int(goal_id_str)
        except (ValueError, TypeError):
            continue

        score = _goal_candidate_score(f, parsed, goal_id)
        current = candidates.get(goal_id)
        if current is None or score > current[0]:
            candidates[goal_id] = (score, f, parsed)

    for goal_id in sorted(candidates):
        _, f, parsed = candidates[goal_id]
        try:
            # Savepoint per goal: one malformed/corrupt file must not abort
            # the whole restore (e.g. legacy files with enum values written
            # as "GoalTemporality.DAILY").
            with db.begin_nested():
                existing = db.query(Goal).filter(Goal.id == goal_id).first()
                if existing:
                    skipped += 1
                    continue

                goal = Goal(
                    id=goal_id,
                    # The file lives in ``user_id``'s vault, so the restored
                    # row must be owned by that tenant — the model default
                    # would silently assign it to the bootstrap owner (#2595).
                    user_id=user_id or 1,
                    title=parsed.get("title", "Untitled"),
                    description=parsed.get("content", ""),
                    temporality=_normalize_enum_value(parsed.get("temporality", "DAILY")),
                    context=_normalize_enum_value(parsed.get("context", "ANY")),
                    measurement_type=_normalize_enum_value(parsed.get("measurement_type", "COUNT")),
                    target_value=float(parsed.get("target_value", 1.0) or 1.0),
                    current_value=float(parsed.get("current_value", 0.0) or 0.0),
                    state=_normalize_enum_value(parsed.get("state", "ACTIVE")),
                    fail_config=_normalize_enum_value(parsed.get("fail_config", "STATIC")),
                    fail_emoji=parsed.get("fail_emoji", "🔴"),
                    color=parsed.get("color", "#c8a96e"),
                    theme=parsed.get("theme", "solid"),
                    max_assignment_days=_parse_frontmatter_int(parsed.get("max_assignment_days")),
                    # Foreign-key refs are deliberately NOT ingested from
                    # frontmatter: the file is user-editable, so planted or
                    # dangling ids would create integrity junk. They are
                    # re-applied in a second pass once every restored goal
                    # exists — and only when the target row exists (#1332).
                    note_id=None,
                    tag_id=None,
                    parent_id=None,
                    is_completed=str(parsed.get("is_completed", "")).lower() == "true",
                    completed_at=datetime.fromisoformat(parsed["completed_at"])
                    if parsed.get("completed_at") and parsed["completed_at"] != "None"
                    else None,
                    source_path=goal_file_source_path(f, user_id),
                )
                db.add(goal)
                db.flush()
            restored += 1
            pending_refs.append((goal_id, parsed))
        except Exception:
            db.rollback()
            failed += 1
            continue

    _apply_restored_goal_refs(db, pending_refs, user_id)

    db.commit()
    result = {"status": "ok", "restored": restored, "skipped": skipped}
    if failed:
        result["failed"] = failed
    return result


def _apply_restored_goal_refs(db: Session, pending_refs: list[tuple[int, dict]], user_id: int | None = 1) -> None:
    """Re-apply FK refs from restored goal frontmatter, whitelisted by existence.

    Frontmatter is untrusted (user-editable files), so ``note_id``/``tag_id``/
    ``parent_id`` are only adopted when the referenced row actually exists,
    ``parent_id`` additionally must not close a goal-parent cycle (#1332), and
    every referenced row must belong to the same tenant — a planted file must
    never link a restored goal to another user's note/tag/goal (#2595).
    Running after all files are restored also lets a child pick up a parent
    that was restored from a later file in the same pass.
    """
    from models.note import Note

    tenant = user_id or 1
    for goal_id, parsed in pending_refs:
        goal = db.get(Goal, goal_id)
        if goal is None or goal.user_id != tenant:
            continue

        note_id = _parse_frontmatter_int(parsed.get("note_id"))
        note = db.get(Note, note_id) if note_id is not None else None
        if note is not None and note.user_id == tenant:
            goal.note_id = note_id

        tag_id = _parse_frontmatter_int(parsed.get("tag_id"))
        tag = db.get(Tag, tag_id) if tag_id is not None else None
        if tag is not None and tag.user_id == tenant:
            goal.tag_id = tag_id

        parent_id = _parse_frontmatter_int(parsed.get("parent_id"))
        parent = db.get(Goal, parent_id) if parent_id is not None else None
        if parent_id is not None and parent_id != goal_id and parent is not None and parent.user_id == tenant:
            # Walk the ancestor chain — two planted files must not create a
            # parent loop. The walk stops at any ancestor outside the tenant:
            # a cross-user chain can never be adopted.
            seen = {goal_id}
            cur: int | None = parent_id
            cycle = False
            while cur is not None:
                if cur in seen:
                    cycle = True
                    break
                seen.add(cur)
                ancestor = db.get(Goal, cur)
                cur = ancestor.parent_id if ancestor is not None and ancestor.user_id == tenant else None
            if not cycle:
                goal.parent_id = parent_id


def write_daily(db: Session, target_date: date | None = None, user_id: int | None = 1) -> bool:
    """Write the event-driven daily note for a logical ritual day.

    The note is machine-owned only inside explicit section markers. Regeneration
    is idempotent and atomic, and user text outside those markers is preserved.

    ``user_id`` scopes the gamification data rendered into the note
    (UserStats / StreakRecord / XPEvent / DailySession are per-user since
    #2593) — callers pass the owner of the ritual day the note covers.
    """
    daily_dir = get_daily_dir(user_id)
    if not daily_dir:
        return False

    # An explicit ``None`` caller targets the default tenant's vault — same
    # fallback as ``_get_notes_created_today``/``_get_top_tags_week`` (#2595).
    user_id = user_id or 1

    # Generated copy follows the user's UI locale at write time (#2571).
    S = _vs(get_user_locale(db, user_id))

    # The daily note belongs to the logical (cutoff-aware) day (#1818) —
    # same definition of "today" as XP, streaks, mood and the ritual.
    today = target_date or get_logical_today()
    # Filename + H1 come from a fixed preset→pattern map (#2482); the
    # frontmatter ``date:`` below stays ISO regardless of the preset.
    filename_pattern, title_pattern = daily_note_date_patterns()
    filepath = daily_dir / f"{today.strftime(filename_pattern)}.md"

    stats = db.query(UserStats).filter(UserStats.user_id == user_id).first()
    streak_record = (
        db.query(StreakRecord).filter(StreakRecord.user_id == user_id, StreakRecord.activity_date == today).first()
    )
    xp_today = streak_record.xp_earned if streak_record else 0

    notes_today = _get_notes_created_today(db, today, user_id)
    top_tags = _get_top_tags_week(db, user_id)

    from models.calendar_task import CalendarTask
    from models.daily_session import CLOSE_MODE_MANUAL, STARTUP_COMPLETED, STARTUP_SKIPPED, DailySession
    from models.gamification import XPEvent
    from models.mood_entry import MoodEntry

    # The session lookup is user-scoped (#2595 review): ``(user_id, day)`` is
    # unique, and an unscoped ``.first()`` could render another tenant's
    # plan/mood/retro into this user's daily note. UserStats, StreakRecord,
    # XPEvent, Goal and CalendarTask are scoped the same way (#2592/#2593).
    session = db.query(DailySession).filter(DailySession.user_id == user_id, DailySession.day == today).first()
    plan = dict(session.plan_json or {}) if session is not None else {}
    goal_ids = {
        goal_id
        for goal_id in [
            plan.get("primary_goal_id"),
            *(plan.get("secondary_goal_ids") or []),
            *(plan.get("carry_over_goal_ids") or []),
            *(plan.get("dropped_goal_ids") or []),
        ]
        if isinstance(goal_id, int)
    }
    goals = (
        {g.id: g for g in db.query(Goal).filter(Goal.user_id == user_id, Goal.id.in_(goal_ids)).all()}
        if goal_ids
        else {}
    )

    def goal_line(goal_id: int) -> str:
        goal = goals.get(goal_id)
        if goal is None:
            return S["goal_unavailable"].format(goal_id=goal_id)
        mark = "x" if goal.is_completed else " "
        return f"- [{mark}] {goal.title}"

    primary_id = plan.get("primary_goal_id")
    primary_lines = [goal_line(primary_id)] if isinstance(primary_id, int) else [S["no_primary"]]
    secondary_lines = [goal_line(gid) for gid in plan.get("secondary_goal_ids") or []] or [S["no_secondary"]]

    light_task_ids = [gid for gid in plan.get("light_task_ids") or [] if isinstance(gid, int)]
    if light_task_ids:
        from sqlalchemy import or_

        task_filter = or_(CalendarTask.date == today, CalendarTask.id.in_(light_task_ids))
    else:
        task_filter = CalendarTask.date == today
    calendar_tasks = (
        db.query(CalendarTask)
        .filter(CalendarTask.user_id == user_id, task_filter)
        .order_by(CalendarTask.start_time.asc(), CalendarTask.created_at.asc())
        .all()
    )
    tasks_by_id = {task.id: task for task in calendar_tasks}

    def task_text(task: CalendarTask) -> str:
        mark = "x" if task.done else " "
        if task.start_time:
            end = f"–{task.end_time.strftime('%H:%M')}" if task.end_time else ""
            when = f"{task.start_time.strftime('%H:%M')}{end}"
        else:
            when = S["all_day"]
        return f"- [{mark}] {when} — {task.title}"

    light_lines = []
    for task_id in light_task_ids:
        task = tasks_by_id.get(task_id)
        light_lines.append(task_text(task) if task is not None else goal_line(task_id))
    if not light_lines:
        light_lines = [S["no_light_tasks"]]
    block_lines = [task_text(task) for task in calendar_tasks] or [S["no_blocks"]]

    mood_entry = None
    if session is not None:
        mood_entry = (
            db.query(MoodEntry).filter(MoodEntry.user_id == session.user_id, MoodEntry.entry_date == today).first()
        )
    mood_text = f"{mood_entry.score}/5" if mood_entry is not None else S["not_recorded"]
    # Check-in energy rides in ``plan_json["checkin"]["energy"]`` (step data,
    # #1809). Only a sane 1-5 integer renders — anything else stays unlogged.
    checkin = plan.get("checkin")
    energy = checkin.get("energy") if isinstance(checkin, dict) else None
    energy_valid = isinstance(energy, int) and not isinstance(energy, bool) and 1 <= energy <= 5
    energy_text = f"{energy}/5" if energy_valid else S["not_recorded"]
    plan_text = "\n".join(
        [
            S["sec_status"],
            S["mood"].format(value=mood_text),
            S["energy"].format(value=energy_text),
            "",
            S["sec_primary"],
            *primary_lines,
            "",
            S["sec_secondary"],
            *secondary_lines,
            "",
            S["sec_light"],
            *light_lines,
            "",
            S["sec_blocks"],
            *block_lines,
        ]
    )
    if session is None:
        plan_text += f"\n\n{S['startup_pending']}"
    elif session.startup_status == STARTUP_SKIPPED:
        plan_text += f"\n\n{S['startup_skipped']}"
    elif session.startup_status != STARTUP_COMPLETED:
        plan_text += f"\n\n{S['startup_in_progress']}"

    # Progress is derived from current goal state and pomodoro XP events whose
    # UTC timestamps map onto this cutoff-aware ritual day. The day filter
    # runs in SQL as an indexed ``created_at`` range — the cutoff-aware
    # bounds of ``today`` in naive UTC — instead of loading every
    # ``pomodoro_completed`` row ever written and filtering in Python (#2016).
    from services.gamification_engine import _logical_day_bounds_utc

    planned_goals = list(goals.values())
    done_goals = [g for g in planned_goals if g.is_completed]
    pomodoro_count = 0
    focus_minutes = 0
    start_utc, end_utc = _logical_day_bounds_utc(today)
    pomodoro_rows = (
        db.query(XPEvent.metadata_json)
        .filter(
            XPEvent.user_id == user_id,
            XPEvent.event_type == "pomodoro_completed",
            XPEvent.created_at >= start_utc,
            XPEvent.created_at < end_utc,
        )
        .all()
    )
    for (metadata_json,) in pomodoro_rows:
        pomodoro_count += 1
        try:
            metadata = json.loads(metadata_json or "{}")
            focus_minutes += int(metadata.get("duration_minutes") or 0)
        except (ValueError, TypeError):
            pass
    progress_lines = [
        S["plan_goals_done"].format(done=len(done_goals), total=len(planned_goals)) if planned_goals else S["no_plan"],
        S["pomodoros"].format(count=pomodoro_count),
        S["focus_minutes"].format(minutes=focus_minutes),
    ]
    if done_goals:
        progress_lines.extend(["", S["sec_completed"], *[f"- {g.title}" for g in done_goals]])
    progress_text = "\n".join(progress_lines)

    carried = plan.get("carry_over_goal_ids") or []
    dropped = plan.get("dropped_goal_ids") or []

    def planned_goal_title(goal_id: int) -> str:
        goal = goals.get(goal_id)
        return goal.title if goal is not None else S["goal_ref"].format(goal_id=goal_id)

    if session is not None and session.closed_at is not None:
        close_label = S["close_manual"] if session.close_mode == CLOSE_MODE_MANUAL else S["close_auto"]
        result_lines = [
            S["close_label"].format(mode=close_label),
            S["day_xp"].format(xp=xp_today),
            S["focus_minutes"].format(minutes=focus_minutes),
        ]
        if session.retro_line:
            result_lines.append(S["retro"].format(line=session.retro_line))
        if done_goals:
            result_lines.extend(["", S["sec_done"], *[f"- {g.title}" for g in done_goals]])
        if carried:
            result_lines.extend(
                [
                    "",
                    S["sec_carried"],
                    *[f"- {planned_goal_title(gid)}" for gid in carried],
                ]
            )
        if dropped:
            result_lines.extend(
                [
                    "",
                    S["sec_dropped"],
                    *[f"- {planned_goal_title(gid)}" for gid in dropped],
                ]
            )
    else:
        result_lines = [S["day_open"]]
    result_text = "\n".join(result_lines)

    activity_text = "\n".join(
        [
            S["xp_earned"].format(xp=xp_today),
            S["streak"].format(days=stats.current_streak if stats else 0),
            S["xp_total"].format(xp=stats.total_xp if stats else 0),
            "",
            S["sec_notes_today"],
            _format_note_list(notes_today, S),
            "",
            S["sec_top_tags"],
            _format_tag_list(top_tags, S),
        ]
    )

    startup_value = session.startup_status if session is not None else "open"
    closed_value = session.close_mode if session is not None and session.close_mode else "open"
    frontmatter = {
        "joidy_generated": True,
        "date": today.isoformat(),
        "xp_earned": xp_today,
        "streak_day": stats.current_streak if stats else 0,
        "startup": startup_value,
        "closed": closed_value,
        "primary_goal": primary_id if isinstance(primary_id, int) else "",
    }
    return _write_generated_note(
        filepath,
        title=f"Daily Journal — {today.strftime(title_pattern)}",
        frontmatter=frontmatter,
        sections={
            "plan": f"{S['sec_plan']}\n\n{plan_text}",
            "progress": f"{S['sec_progress']}\n\n{progress_text}",
            "activity": f"{S['sec_activity']}\n\n{activity_text}",
            "result": f"{S['sec_result']}\n\n{result_text}",
        },
    )


def write_objectives(db: Session, user_id: int | None = 1) -> bool:
    obj_dir = get_objectives_dir(user_id)
    if not obj_dir:
        return False

    # Bounded batch (#2275): most recent goals first; a vault with more
    # goals than the cap writes the rest on the next pass.
    goals = (
        db.query(Goal)
        .filter(Goal.user_id == (user_id or 1))
        .order_by(Goal.created_at.desc())
        .limit(_VAULT_WRITE_BATCH_LIMIT)
        .all()
    )
    for goal in goals:
        write_goal_file(db, goal, obj_dir, user_id=user_id)
    # #1583 — ``write_goal_file`` only assigns ``source_path`` in-memory;
    # without this commit the /vault/write-objectives pass wrote the files
    # but its ``source_path`` updates were discarded at session close.
    db.commit()
    return True


def write_goal_file(db: Session, goal: Goal, obj_dir: Path, user_id: int | None = 1) -> Path | None:
    s = slugify(goal.title)
    filepath = obj_dir / f"{goal.id}_{s}.md"

    frontmatter = {
        "goal_id": goal.id,
        "joidy_managed": True,
        "temporality": goal.temporality,
        "context": goal.context,
        "measurement_type": goal.measurement_type,
        "target_value": goal.target_value,
        "current_value": goal.current_value,
        "state": goal.state,
        "fail_config": goal.fail_config,
        "fail_emoji": goal.fail_emoji,
        "color": goal.color,
        "theme": goal.theme,
        "note_id": goal.note_id,
        "tag_id": goal.tag_id,
        "parent_id": goal.parent_id,
        "max_assignment_days": goal.max_assignment_days,
        "is_completed": goal.is_completed,
        "completed_at": goal.completed_at.isoformat() if goal.completed_at else None,
    }

    content_lines = ["---"]
    for k, v in frontmatter.items():
        if v is not None:
            key = _frontmatter_key(k)
            if key is not None:
                content_lines.append(f"{key}: {_frontmatter_scalar(v)}")
    content_lines.append("---\n")

    content_lines.append(f"# {goal.title}\n")
    if goal.description:
        content_lines.append(f"\n{goal.description}\n")

    _atomic_write_text(filepath, "\n".join(content_lines))

    goal.source_path = goal_file_source_path(filepath, user_id)
    return filepath


def slugify(text: str) -> str:
    import re

    text = text.lower()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_]+", "-", text)
    text = re.sub(r"-+", "-", text)
    return text.strip("-")


def write_skills(db: Session, user_id: int | None = 1) -> bool:
    skills_dir = get_skills_dir(user_id)
    if not skills_dir:
        return False
    filepath = skills_dir / "skills.md"
    locale = get_user_locale(db, user_id or 1)
    S = _vs(locale)

    # Bounded batch (#2275): top skills by note count, and only the tags the
    # tree actually renders — previously this hydrated the whole Tag table.
    # Owner-scoped since #2593 (skills are per-user).
    skills = (
        db.query(Skill)
        .filter(Skill.user_id == user_id, Skill.level != "locked")
        .order_by(Skill.note_count.desc())
        .limit(_VAULT_WRITE_BATCH_LIMIT)
        .all()
    )
    tag_ids = {skill.tag_id for skill in skills}
    tags = (
        {t.id: t for t in db.query(Tag).filter(Tag.user_id == (user_id or 1), Tag.id.in_(tag_ids)).all()}
        if tag_ids
        else {}
    )

    lines = []
    root_skills = [s for s in skills if tags.get(s.tag_id) and tags[s.tag_id].parent_id is None]
    for skill in root_skills:
        tag = tags[skill.tag_id]
        lines.append(
            f"## {tag.name} ({_level_display(skill.level, locale)} — {S['skill_notes'].format(count=skill.note_count)})"
        )
        _write_skill_children(skill.tag_id, skills, tags, lines, S, locale, indent=1)

    skills_text = "\n".join(lines) if lines else S["no_skills"]
    return _write_generated_note(
        filepath,
        title=S["skills_title"],
        frontmatter={"joidy_generated": True},
        sections={"skills": skills_text},
    )


def _get_notes_created_today(db: Session, today: date, user_id: int | None = 1) -> list:
    """Notes created on ``today`` — scoped to ``user_id`` (#2595): a
    non-bootstrap user's daily note must never list another user's notes."""
    from datetime import datetime

    from models.note import Note

    start = datetime.combine(today, datetime.min.time())
    end = datetime.combine(today, datetime.max.time())
    return db.query(Note).filter(Note.user_id == (user_id or 1), Note.created_at >= start, Note.created_at <= end).all()


def _get_top_tags_week(db: Session, user_id: int | None = 1) -> list:
    """Most active tags over the last week on ``user_id``'s notes (#2595)."""
    from datetime import timedelta

    from models.note import Note, Tag

    week_ago = datetime.now(UTC) - timedelta(days=7)
    results = (
        db.query(Tag.name, Tag.id)
        .join(NoteTag, NoteTag.tag_id == Tag.id)
        .join(Note, Note.id == NoteTag.note_id)
        .filter(Note.user_id == (user_id or 1), Note.updated_at >= week_ago)
        .group_by(Tag.id)
        .limit(5)
        .all()
    )
    return results


def _format_note_list(notes: list[Any], S: dict[str, str] | None = None) -> str:
    if not notes:
        return (S or _vs("es"))["no_notes_today"]
    return "\n".join(f"- {n.title}" for n in notes)


def _format_tag_list(tags: list[tuple[str, Any]], S: dict[str, str] | None = None) -> str:
    if not tags:
        return (S or _vs("es"))["no_week_activity"]
    return "\n".join(f"- {name}" for name, _ in tags)


def _format_goals(goals: list[Goal], db: Session, checked: bool, S: dict[str, str] | None = None) -> str:
    if not goals:
        return (S or _vs("es"))["none"]
    check = "x" if checked else " "
    lines = []
    for g in goals:
        progress = _goal_progress(g, db, S)
        lines.append(f"- [{check}] {g.title}{progress}")
    return "\n".join(lines)


def _goal_progress(goal: Goal, db: Session, S: dict[str, str] | None = None) -> str:
    if goal.tag_id:
        from models.note import NoteTag

        count = db.query(NoteTag).filter(NoteTag.tag_id == goal.tag_id).count()
        return (S or _vs("es"))["notes_fraction"].format(count=count, target=int(goal.target_value))
    return ""


def _write_skill_children(
    parent_id: int,
    skills: list[Skill],
    tags: dict[int, Tag],
    lines: list[str],
    S: dict[str, str] | None = None,
    locale: str = "es",
    indent: int = 1,
) -> None:
    S = S or _vs("es")
    children = [s for s in skills if tags.get(s.tag_id) and tags[s.tag_id].parent_id == parent_id]
    prefix = "  " * indent + "↳ "
    for skill in children:
        tag = tags[skill.tag_id]
        lines.append(
            f"{prefix}{tag.name} "
            f"({_level_display(skill.level, locale)} — {S['skill_notes'].format(count=skill.note_count)})"
        )
        _write_skill_children(skill.tag_id, skills, tags, lines, S, locale, indent + 1)


def _level_display(level: str, locale: str = "es") -> str:
    return _LEVEL_NAMES.get(locale, _LEVEL_NAMES["es"]).get(level, level.title())
