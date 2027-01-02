import json
import logging
import os
import re
from datetime import UTC, datetime

from config import settings
from models.note import EmbeddingFailure, Note, NoteEmbedding, NoteLink, NoteTag, Tag
from services.gamification_engine import (
    GamificationResult,
    no_award_result,
    process_event,
)
from services.goal_service import sync_goals_from_note
from services.joidy_vault_writer import is_objectives_vault_path
from services.response_cache import invalidate_cache_groups
from services.sanitizer import sanitize_content, sanitize_tag, sanitize_title
from services.skill_tree import sync_skills, sync_skills_for_tags
from services.tag_graph import (
    rebuild_tag_cooccurrences,
    sync_tag_cooccurrences_for_tags,
)
from services.vault_paths import normalize_source_path, open_confined_vault_file, resolve_confined_source_path
from sqlalchemy import func, insert
from sqlalchemy.orm import Session, selectinload

logger = logging.getLogger(__name__)

# Provenance reserved for ingested (pre-existing) content — the notes router
# already clamps these to "joidy" for non-internal callers (#1332). Content
# arriving under them, or via ``from_vault`` watcher/webhook traffic, is
# inventory rather than accomplishment and must never award XP or
# streak/first-of-day credit (#1828). A genuinely new vault write cannot be
# distinguished from migrated or sync-dropped content, so the anti-farming
# rule is conservative: no vault-ingested write earns anything.
_IMPORT_SOURCES = {"obsidian", "import"}

# XP events attributable to a note's lifetime and therefore reversible on
# deletion: the creation award (the creation event itself plus the per-tag
# ``tag_added`` rows fired during ``create_note``, which carry ``note_id``
# metadata since #1828), every ``note_edited`` award from ``update_note``,
# and the rows that activity *unlocked* — the first-of-day ``daily_activity``
# bonus and global ``streak_milestone_*`` payouts carry the triggering
# ``note_id`` in their metadata. Without the follow-on rows a
# create→delete churn cycle would still bank the daily bonus and milestone
# XP; without the edit rows it would farm ``note_edited`` XP.
_REVERSIBLE_XP_EVENT_TYPES = (
    "note_created",
    "note_imported_obsidian",
    "tag_added",
    "note_edited",
    "daily_activity",
)

# Bound on content-controlled fan-out (#2275): a note can carry an unbounded
# number of ``[[wikilinks]]``; the extracted titles feed a single ``IN()``
# predicate and the per-target link insert, so cap them at a generous value.
MAX_WIKILINK_TARGETS = 500

# Frontmatter markers of machine-owned vault files (#2620) — same block
# grammar as ``goal_service._is_joidy_goal_file``: ``joidy_managed`` marks
# the user-editable goal files ``write_goal_file`` renders, ``joidy_generated``
# marks fully machine-owned artifacts (the watcher already skips these, but
# webhook-sourced vault events can still deliver them).
_JOIDY_FILE_FRONTMATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---", re.DOTALL)
_JOIDY_OWNED_MARKER = re.compile(r"^joidy_(?:managed|generated):[ \t]*true[ \t]*$", re.MULTILINE | re.IGNORECASE)


def _is_joidy_authored_vault_file(content: str) -> bool:
    """True when ``content`` carries a machine-owned frontmatter marker.

    Files rendered by ``joidy_vault_writer`` (``joidy_managed``/``joidy_generated``)
    are Joidy's own output: a vault event for them is the write round-tripping
    through the watcher, never an external edit (#2620).
    """
    match = _JOIDY_FILE_FRONTMATTER.match(content or "")
    return match is not None and bool(_JOIDY_OWNED_MARKER.search(match.group(1)))


def _is_vault_write_echo(note: Note, *, content: str | None, source_path: str | None) -> bool:
    """True when a ``from_vault`` payload echoes what the note already stores.

    The watcher PUT always carries the whole file: when the post-sanitize
    content and the normalized ``source_path`` already match the stored note,
    the rest of the payload can carry no new information — the title comes
    from frontmatter inside ``content`` or the filename inside
    ``source_path``, and the tag list is parsed from those same bytes.
    Title and tags are deliberately NOT compared: Joidy's own serialization
    does not round-trip through the watcher's extractor (``# Tags: [[x]]``
    lines, filename-derived ``.title()`` casing), so requiring them equal
    would miss real echoes — and applying them is what clobbered user
    titles/tags on every save (#2620).
    """
    if content is None:
        return False
    if sanitize_content(content) != note.content:
        return False
    return source_path is None or normalize_source_path(source_path, note.user_id) == note.source_path


def _note_xp_awards_by_note(db: Session, note_ids: set[int], user_id: int = 1) -> dict[int, int]:
    """Return each note's lifetime award as recorded in the XPEvent ledger
    (#1828): creation XP plus every ``note_edited`` award attributed to it.

    Deletion reversal must reconcile with the ledger rather than assume flat
    values: imported notes (zero award) revert zero, and notes awarded under a
    different XP table revert what they were really granted. Attribution goes
    through the indexed ``XPEvent.note_id`` column (#2016) — populated on
    insert from ``metadata_json.note_id`` and backfilled for historical
    rows — so this is a grouped index lookup, not a LIKE scan. Rows without
    attribution (e.g. ``tag_added`` events written before #1828) cannot be
    reconciled and are not reverted.
    """
    from models.gamification import XPEvent

    if not note_ids:
        return {}
    rows = (
        db.query(XPEvent.note_id, func.sum(XPEvent.xp))
        .filter(
            XPEvent.user_id == user_id,
            XPEvent.note_id.in_(note_ids),
            (XPEvent.event_type.in_(_REVERSIBLE_XP_EVENT_TYPES)) | XPEvent.event_type.like("streak_milestone_%"),
            XPEvent.xp > 0,
        )
        .group_by(XPEvent.note_id)
        .all()
    )
    return {note_id: int(total or 0) for note_id, total in rows if note_id is not None}


def _revoke_freeze_grants_by_note(db: Session, note_ids: set[int], user_id: int = 1) -> int:
    """Revoke streak-freeze grants a deleted note unlocked (#1828).

    ``streak_freeze_earned`` rows are note-attributed like the milestone XP
    they accompany — a churned milestone must not leave its shield behind.
    Attribution uses the indexed ``note_id`` column (#2016); only the
    ``granted`` count still comes out of ``metadata_json``. Returns the
    number of shields revoked.
    """
    from models.gamification import UserStats, XPEvent

    if not note_ids:
        return 0
    rows = (
        db.query(XPEvent.metadata_json)
        .filter(
            XPEvent.user_id == user_id,
            XPEvent.event_type == "streak_freeze_earned",
            XPEvent.note_id.in_(note_ids),
        )
        .all()
    )
    revoke = 0
    for (metadata_json,) in rows:
        try:
            metadata = json.loads(metadata_json)
        except (TypeError, ValueError):
            continue
        if isinstance(metadata, dict):
            revoke += int(metadata.get("granted") or 0)
    if not revoke:
        return 0
    # Row lock (#2138): the freeze counters are read-modify-write — serialize
    # against concurrent process_event awards on the owner's stats row.
    stats = db.query(UserStats).filter(UserStats.user_id == user_id).with_for_update().first()
    if stats:
        stats.streak_freezes = max(0, (stats.streak_freezes or 0) - revoke)
        stats.streak_freezes_earned = max(0, (stats.streak_freezes_earned or 0) - revoke)
        db.add(
            XPEvent(
                user_id=user_id,
                event_type="streak_freeze_revoked",
                xp=0,
                metadata_json=json.dumps({"revoked": revoke, "note_ids": sorted(note_ids)}),
            )
        )
    return revoke


def rebuild_derived_data(db: Session, user_id: int = 1) -> None:
    """Rebuild the derived tag graph and skill table after bulk note imports."""
    rebuild_tag_cooccurrences(db, user_id)
    sync_skills(db, user_id)


def write_to_vault(note: Note, from_vault: bool = False) -> bool:
    """Write note content back to the vault file if source_path is set.

    Avoids writing when the update came from the vault watcher (which would
    trigger a feedback loop) and skips no-op writes where the file already
    has the same content.

    Confinement (#1287, #1314): the target is resolved with
    ``resolve_confined_source_path`` — realpath + commonpath against the
    effective vault root, ``.md`` only, and no hidden dirs (``.obsidian`` …)
    or hidden directories — so prefix confusion (``/vault_evil``) and planted
    symlinks can never redirect the write outside the vault.
    """
    if from_vault:
        return False
    if not note.source_path:
        return False
    if not settings.vault_path:
        return False
    try:
        # The vault mount itself must already be a real directory — without
        # this guard a misconfigured path would let makedirs() fabricate a
        # vault subtree anywhere on the filesystem. The per-user tenancy root
        # (``.users/{id}``, #2595) is materialized by ``create_parents`` on
        # first write — keyed by the note's own ``user_id``, never by the
        # request, so a stored path can only ever land in its owner's root.
        if not os.path.isdir(os.path.realpath(settings.vault_path)):
            return False
        full_path = resolve_confined_source_path(note.source_path, user_id=note.user_id)
        if full_path is None:
            return False
        try:
            with open_confined_vault_file(full_path, "r", user_id=note.user_id) as f:
                current: str | None = f.read()
        except (FileNotFoundError, UnicodeDecodeError):
            current = None
        if current is not None and current == note.content:
            return True
        with open_confined_vault_file(full_path, "w", create_parents=True, user_id=note.user_id) as f:
            f.write(note.content)
        return True
    except Exception:  # noqa: BLE001 — vault write is best-effort; the note update already succeeded
        logger.warning("write_to_vault failed for note %s (%s)", note.id, note.source_path, exc_info=True)
        return False


def note_to_response(note: Note) -> dict:
    from sqlalchemy import inspect

    insp = inspect(note)
    content = ""
    if "content" not in insp.unloaded:
        content = note.content

    return {
        "id": note.id,
        "title": note.title,
        "content": content,
        "source": note.source,
        "source_path": note.source_path,
        "tags": [nt.tag.name for nt in note.tags if nt.tag],
        "created_at": note.created_at.isoformat() + "Z",
        "updated_at": note.updated_at.isoformat() + "Z",
    }


def get_or_create_tag(db: Session, name: str, user_id: int = 1) -> Tag:
    # Sanitize at the chokepoint so every tag-creation path (note tags, bulk
    # ops, AI tag acceptance) applies the same normalization (#1322). Tag
    # names are unique per user — the lookup never crosses accounts (#2591).
    normalized = sanitize_tag(name)
    tag = db.query(Tag).filter(Tag.user_id == user_id, Tag.name == normalized).first()
    if not tag:
        tag = Tag(name=normalized, user_id=user_id)
        db.add(tag)
        db.flush()
    return tag


def _extract_wikilink_titles(content: str) -> list[str]:
    """Extract unique WikiLink target titles from ``[[Title]]`` / ``[[Title|Alias]]`` in O(n) time.

    Returns at most ``MAX_WIKILINK_TARGETS`` titles (#2275): the count is
    content-controlled, so extraction stops early once the cap is reached
    and downstream queries/writes stay bounded.
    """
    if not content or "[[" not in content:
        return []
    titles: set[str] = set()
    pos = 0
    length = len(content)
    while pos < length:
        start = content.find("[[", pos)
        if start == -1:
            break
        close_bracket = content.find("]", start + 2)
        if close_bracket == -1:
            break
        if close_bracket + 1 < length and content[close_bracket + 1] == "]":
            inner = content[start + 2 : close_bracket]
            if "|" in inner:
                target_part, alias_part = inner.split("|", 1)
                target = target_part.strip() if alias_part else ""
            else:
                target = inner.strip()
            if target:
                titles.add(target)
                if len(titles) >= MAX_WIKILINK_TARGETS:
                    return list(titles)
            pos = close_bracket + 2
        else:
            pos = close_bracket + 1
    return list(titles)


def sync_note_links(db: Session, source_note_id: int, content: str, user_id: int = 1) -> None:
    """Parse WikiLinks and update note_links table for a note.

    Link targets resolve inside the owner's notes only — a ``[[Title]]`` in
    one user's note never links to another user's same-titled note (#2591).
    """
    db.query(NoteLink).filter(NoteLink.source_note_id == source_note_id, NoteLink.user_id == user_id).delete()

    unique_titles = _extract_wikilink_titles(content)
    if not unique_titles:
        db.flush()
        return

    # Single bounded case-insensitive exact match (#2275): the previous
    # OR-of-ILIKEs had a content-controlled clause count that seq-scanned
    # the unindexed ``notes.title`` once per clause, and treated ``%``/``_``
    # inside link titles as LIKE wildcards (over-linking). The title count
    # is already capped by ``_extract_wikilink_titles``.
    lowered_titles = [t.lower() for t in unique_titles]
    targets = db.query(Note).filter(Note.user_id == user_id, func.lower(Note.title).in_(lowered_titles)).all()
    for target in targets:
        db.add(NoteLink(source_note_id=source_note_id, target_note_id=target.id, user_id=user_id))

    db.flush()


def create_note(
    db: Session,
    *,
    title: str,
    content: str,
    tags: list[str],
    source: str,
    source_path: str | None,
    rebuild_derived_data: bool = True,
    from_vault: bool = False,
    sync_goals: bool = True,
    xp_eligible: bool = True,
    user_id: int = 1,
) -> tuple[Note | None, GamificationResult | None]:
    title = sanitize_title(title)
    content = sanitize_content(content)
    tags = [sanitize_tag(t) for t in tags if sanitize_tag(t)]
    # Re-map client-side vault domains (host path from .env) onto the effective
    # vault root so writes and watcher dedup (#1099) stay consistent.
    source_path = normalize_source_path(source_path, user_id)

    # Goal files live in the managed objectives folder and are owned by Goal
    # rows — the watcher used to import them as regular notes, duplicating
    # every goal into the notes tree. ``joidy_managed`` must stay
    # importable for daily notes, so the exclusion is folder-scoped.
    # ``(None, None)`` is the skip sentinel: the router answers watcher
    # traffic a quiet 204 (the event is resolved, not an error) and a direct
    # client write a 400.
    if source_path is not None and is_objectives_vault_path(source_path, user_id):
        return None, None

    # Idempotent creation by source_path — pressing the daily-note button
    # twice must not create duplicate notes pointing at the same file. The
    # dedup scopes to the owner: different users may legitimately track the
    # same vault path (#2591).
    if source_path:
        existing = db.query(Note).filter(Note.user_id == user_id, Note.source_path == source_path).first()
        if existing is not None:
            return existing, GamificationResult(
                xp_awarded=0,
                total_xp=0,
                current_streak=0,
                plant_stage=0,
                message="La nota ya existe para este archivo del vault.",
            )

    note = Note(title=title, content=content, source=source, source_path=source_path, user_id=user_id)
    db.add(note)
    db.flush()
    touched_tag_ids: set[int] = set()

    # Ingestion of pre-existing content (vault watcher, webhook, bulk import)
    # is not an accomplishment: skip the creation event, the per-tag awards
    # and any streak/first-of-day side effects entirely (#1828).
    earns_xp = xp_eligible and not from_vault and source not in _IMPORT_SOURCES
    # Substance measure for the engine's trivial-content floor (#1828).
    substance_chars = len(content.strip())

    for tag_name in tags:
        tag = get_or_create_tag(db, tag_name, user_id)
        db.add(NoteTag(note_id=note.id, tag_id=tag.id, user_id=user_id))
        touched_tag_ids.add(tag.id)
        if earns_xp:
            # The note_id lets deletion reversal attribute this creation-time
            # tag award back to the note, and content_length lets the engine
            # apply the substance floor to the whole create burst — tags on a
            # trivial note mint nothing either (#1828).
            process_event(
                db,
                "tag_added",
                {"note_id": note.id, "content_length": substance_chars},
                user_id=user_id,
            )

    if earns_xp:
        gami = process_event(
            db,
            "note_created",
            {"note_id": note.id, "content_length": substance_chars},
            user_id=user_id,
        )
    else:
        gami = no_award_result(db, user_id=user_id)

    sync_note_links(db, note.id, content, user_id)
    if sync_goals:
        sync_goals_from_note(db, note.id, content)
    if rebuild_derived_data:
        sync_tag_cooccurrences_for_tags(db, touched_tag_ids, user_id)

    db.commit()
    db.refresh(note)
    if rebuild_derived_data:
        sync_skills_for_tags(db, touched_tag_ids, user_id)
    if source_path and not from_vault:
        write_to_vault(note)
        from services.sync_service import update_local_mtime

        update_local_mtime(db, note.id, user_id=note.user_id)
        db.commit()
    invalidate_cache_groups("notes")

    # Broadcast a vault_synced event when the note came from the vault so the
    # frontend can distinguish vault syncs from manual creations (#73). Its
    # payload is a strict superset of note_created (same note_id + title plus
    # source_path) and triggers the same frontend refetch + toast, so the
    # generic frame is skipped for vault-sourced notes — halving the
    # per-write fan-out during bulk imports (#1525).
    #
    # Exception (#2620): a file carrying Joidy's machine-authored marker
    # (``joidy_managed`` — the goal files ``write_goal_file`` renders — or
    # ``joidy_generated``) is the echo of Joidy's own write even when no note
    # existed for it yet (goal files live under ``Goal.source_path``, so the
    # watcher POST is the note's first import). The note is still created,
    # but neither frame fires — nothing external happened.
    if source != "obsidian":
        try:
            from routers.websocket import broadcast_note_created

            broadcast_note_created(note.id, note.title, user_id=user_id)
        except Exception:  # noqa: S110 — best-effort realtime broadcast; websocket must not fail the write
            pass
    elif not _is_joidy_authored_vault_file(content):
        try:
            from routers.websocket import broadcast_vault_synced

            broadcast_vault_synced(note.id, note.title, note.source_path, user_id=user_id)
        except Exception:  # noqa: S110 — best-effort realtime broadcast; websocket must not fail the write
            pass

    return note, gami


def update_note(
    db: Session,
    note_id: int,
    *,
    title: str | None = None,
    content: str | None = None,
    tags: list[str] | None = None,
    source_path: str | None = None,
    source: str | None = None,
    rebuild_derived_data: bool = True,
    from_vault: bool = False,
    user_id: int = 1,
    expected_updated_at: str | None = None,
) -> tuple[Note | None, GamificationResult | None]:
    note = db.query(Note).filter(Note.id == note_id, Note.user_id == user_id).first()
    if note is None:
        return None, None

    # Goal files (managed objectives folder) are owned by Goal rows, not the
    # notes domain: a stored path already inside the folder, and a
    # retarget into it, both answer not-found so note APIs can never read or
    # write over a goal file.
    if is_objectives_vault_path(note.source_path, user_id):
        return None, None
    if source_path is not None and is_objectives_vault_path(source_path, user_id):
        return None, None

    # Optimistic-concurrency precondition (#2793): ``expected_updated_at``
    # is the same etag ``DELETE /notes/by-path`` already honors — when the
    # stored row changed since the client's read, refuse the write with 409
    # (ConflictError → HTTP 409 via the DomainError handler) instead of a
    # silent last-writer-wins overwrite.
    if expected_updated_at:
        try:
            expected: datetime | None = datetime.fromisoformat(expected_updated_at.replace("Z", "+00:00"))
        except ValueError:
            expected = None
        if expected is not None and expected.tzinfo is not None:
            expected = expected.astimezone(UTC).replace(tzinfo=None)
        if expected is None or expected != note.updated_at:
            from services.exceptions import ConflictError

            raise ConflictError("Note changed since lookup")

    # Echo suppression (#2620): a vault write Joidy itself performed
    # round-trips through the watcher (~2s debounce) and comes back as a
    # ``from_vault`` PUT of the same bytes. When nothing semantically
    # changed, skip the whole write — applying it used to rewrite identical
    # values, flip ``note.source`` to "obsidian" permanently (making every
    # later Joidy edit broadcast ``vault_synced``), bump ``updated_at``,
    # invalidate the persisted CRDT snapshot, and fire the
    # "Sincronizando vault" pill + toast on every save.
    if from_vault and _is_vault_write_echo(note, content=content, source_path=source_path):
        return note, no_award_result(db)

    gami = None
    touched_tag_ids: set[int] = set()
    # Vault-sourced updates (watcher live events, bulk re-scans, webhook
    # syncs) ingest content the user did not produce through Joidy — same
    # zero-award rule as create_note (#1828). Joidy-side edits of vault notes
    # still earn note_edited as before.
    earns_xp = not from_vault

    if title is not None:
        note.title = sanitize_title(title)
    if source_path is not None:
        note.source_path = normalize_source_path(source_path, user_id)
    if source is not None and not from_vault:
        # Provenance is immutable on vault-originated writes (#2620): the
        # watcher always reports "obsidian", and letting it rewrite ``source``
        # permanently re-provenanced Joidy-authored notes — every later
        # Joidy-side edit then broadcast ``vault_synced`` instead of
        # ``note_updated``. Vault-native notes keep "obsidian" because it is
        # already stored, and it is still set at create/import time.
        note.source = source
    if content is not None:
        content = sanitize_content(content)
        old_len = len(note.content)
        note.content = content
        if earns_xp:
            # The edit-delta substance floor lives in the engine (#1828):
            # small deltas return a zero-award result instead of minting.
            gami = process_event(
                db,
                "note_edited",
                {"note_id": note.id, "delta_chars": abs(len(content) - old_len)},
                user_id=user_id,
            )
    if tags is not None:
        touched_tag_ids = {tag_id for (tag_id,) in db.query(NoteTag.tag_id).filter(NoteTag.note_id == note_id).all()}
        db.query(NoteTag).filter(NoteTag.note_id == note_id).delete()
        db.flush()
        for tag_name in tags:
            clean_tag = sanitize_tag(tag_name)
            if not clean_tag:
                continue
            tag = get_or_create_tag(db, clean_tag, user_id)
            db.add(NoteTag(note_id=note.id, tag_id=tag.id, user_id=user_id))
            touched_tag_ids.add(tag.id)

    if gami is None:
        if earns_xp:
            # Metadata-only writes (title/tags, no content delta) carry a
            # zero delta — the engine floors them to a no-award result.
            gami = process_event(db, "note_edited", {"note_id": note.id, "delta_chars": 0}, user_id=user_id)
        else:
            gami = no_award_result(db, user_id=user_id)

    if content is not None:
        # Invalidate any persisted CRDT snapshot so the next collaborative
        # session initializes from this newer Markdown if no live Yjs room is
        # open (#771). Live rooms receive notify_yjs_external_update below.
        note.crdt_state = None
        sync_note_links(db, note.id, content, user_id)
        sync_goals_from_note(db, note.id, content)
    if tags is not None:
        if rebuild_derived_data:
            sync_tag_cooccurrences_for_tags(db, touched_tag_ids, user_id)

    db.commit()
    db.refresh(note)
    if rebuild_derived_data and touched_tag_ids:
        sync_skills_for_tags(db, touched_tag_ids, user_id)
    if content is not None and not from_vault:
        write_to_vault(note)
        from services.sync_service import update_local_mtime

        update_local_mtime(db, note.id, user_id=note.user_id)
        db.commit()
    if content is not None:
        try:
            from services.collab_service import notify_yjs_external_update

            notify_yjs_external_update(note.id, note.content)
        except Exception as exc:
            logger.debug("Best-effort Yjs external update failed for note %s: %s", note.id, exc)
    invalidate_cache_groups("notes")

    # Broadcast a vault_synced event when the update came from the vault so the
    # frontend can distinguish vault syncs from manual edits (#73). As in
    # create_note, its payload covers note_updated's and drives the same
    # refetch, so the generic frame is only sent for non-vault writes (#1525).
    if from_vault or note.source == "obsidian":
        try:
            from routers.websocket import broadcast_vault_synced

            broadcast_vault_synced(note.id, note.title, note.source_path, user_id=user_id)
        except Exception:  # noqa: S110 — best-effort realtime broadcast; websocket must not fail the write
            pass
    else:
        try:
            from routers.websocket import broadcast_note_updated

            broadcast_note_updated(note.id, note.title, user_id=user_id)
        except Exception:  # noqa: S110 — best-effort realtime broadcast; websocket must not fail the write
            pass

    return note, gami


def delete_note(db: Session, note_id: int, user_id: int = 1, deleted_by: str = "api") -> bool:
    note = db.query(Note).filter(Note.id == note_id, Note.user_id == user_id).first()
    if note is None:
        return False

    # Goal files (managed objectives folder) are not notes — the
    # API must not expose them for deletion either.
    if is_objectives_vault_path(note.source_path, user_id):
        return False

    # Tombstone for client-sync pulls (#2793) — inside the same transaction
    # as the row delete so a sync client always learns about the removal.
    from services.client_sync import ENTITY_NOTE, record_tombstone

    record_tombstone(db, entity_type=ENTITY_NOTE, entity_id=note.id, user_id=user_id, deleted_by=deleted_by)

    touched_tag_ids = {nt.tag_id for nt in note.tags}

    # Revert the XP actually awarded over the note's lifetime to prevent XP
    # farming — reconciled against the ledger (#1828): an imported note that
    # earned nothing reverts zero, and a user note reverts its recorded
    # note_created + creation-time tag_added + note_edited rows rather than a
    # flat guess — so create→edit→delete cycles net zero too.
    from models.gamification import UserStats, XPEvent

    # Row lock (#2138): the XP revert is read-modify-write on the shared
    # stats row — serialize against concurrent process_event awards.
    stats = db.query(UserStats).filter(UserStats.user_id == user_id).with_for_update().first()
    if stats:
        xp_to_revert = _note_xp_awards_by_note(db, {note_id}, user_id).get(note_id, 0)
        if xp_to_revert:
            stats.total_xp = max(0, stats.total_xp - xp_to_revert)
            db.add(
                XPEvent(
                    user_id=user_id,
                    event_type="note_deleted",
                    xp=-xp_to_revert,
                    metadata_json=f'{{"note_id": {note_id}}}',
                )
            )
        _revoke_freeze_grants_by_note(db, {note_id}, user_id)

    db.delete(note)
    sync_tag_cooccurrences_for_tags(db, touched_tag_ids, user_id)
    db.commit()
    sync_skills_for_tags(db, touched_tag_ids, user_id)
    # "gamification" too: delete_note writes UserStats/XPEvent directly
    # (note_deleted XP revert) instead of going through process_event.
    invalidate_cache_groups("notes", "gamification")
    return True


def _deduped_tag_names(tag_names: list[str]) -> list[str]:
    """Sanitize + dedupe (order-preserving) — the bulk-path counterpart of
    ``get_or_create_tag``'s sanitization chokepoint (#1322)."""
    seen: set[str] = set()
    names: list[str] = []
    for name in tag_names:
        cleaned = sanitize_tag(name)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            names.append(cleaned)
    return names


def _get_or_create_tags_bulk(db: Session, tag_names: list[str], user_id: int = 1) -> dict[str, Tag]:
    """Fetch all named tags in one ``IN`` query and batch-create the missing
    ones, instead of one SELECT (and possible INSERT) per tag (#1520)."""
    names = _deduped_tag_names(tag_names)
    if not names:
        return {}
    tags_by_name = {t.name: t for t in db.query(Tag).filter(Tag.user_id == user_id, Tag.name.in_(names)).all()}
    missing = [Tag(name=n, user_id=user_id) for n in names if n not in tags_by_name]
    if missing:
        db.add_all(missing)
        db.flush()
        tags_by_name.update({t.name: t for t in missing})
    return tags_by_name


def bulk_tag_notes(db: Session, note_ids: list[int], tag_names: list[str], user_id: int = 1) -> int:
    """Attach ``tag_names`` to every existing note in ``note_ids`` (#1520).

    Batched equivalent of the old per-note loop: one ``IN`` fetch with
    ``selectinload`` for the notes and their current associations, one
    ``IN`` fetch + batched insert for the tags, and one executemany
    ``note_tags`` insert — a constant number of statements and a single
    commit instead of ~2 round trips per note×tag pair. Missing note ids are
    skipped, existing associations are not duplicated, and duplicate note
    ids in the request cannot produce a duplicate-PK insert. Returns the
    number of new note/tag associations.
    """
    if not note_ids or not tag_names:
        return 0
    notes = db.query(Note).options(selectinload(Note.tags)).filter(Note.user_id == user_id, Note.id.in_(note_ids)).all()
    if not notes:
        return 0
    tags_by_name = _get_or_create_tags_bulk(db, tag_names, user_id)

    touched_tag_ids: set[int] = set()
    rows: list[dict[str, int]] = []
    for note in notes:
        existing = {nt.tag_id for nt in note.tags}
        for tag in tags_by_name.values():
            if tag.id in existing:
                continue
            existing.add(tag.id)
            touched_tag_ids.add(tag.id)
            rows.append({"note_id": note.id, "tag_id": tag.id, "user_id": user_id})
    if rows:
        db.execute(insert(NoteTag), rows)

    if touched_tag_ids:
        sync_tag_cooccurrences_for_tags(db, touched_tag_ids, user_id)
        sync_skills_for_tags(db, touched_tag_ids, user_id)
    db.commit()
    # Same domain as a single-note tag write: NoteTag/cooccurrences/skills
    # feed the tag graph, note-count and skills caches (#1522).
    invalidate_cache_groups("notes")
    return len(rows)


def bulk_untag_notes(db: Session, note_ids: list[int], tag_names: list[str], user_id: int = 1) -> int:
    """Detach ``tag_names`` from every note in ``note_ids`` (#1520).

    One tag ``IN`` lookup, one distinct ``note_tags`` probe for the actually
    touched tags, and a single set-level ``DELETE`` — instead of a Tag +
    NoteTag lookup per note×tag pair. Unknown tag names and notes without
    the association are skipped exactly like the per-item loop. Returns the
    number of associations removed.
    """
    names = _deduped_tag_names(tag_names)
    if not note_ids or not names:
        return 0
    tag_ids = [t.id for t in db.query(Tag).filter(Tag.user_id == user_id, Tag.name.in_(names)).all()]
    if not tag_ids:
        return 0

    assoc_filter = (
        NoteTag.user_id == user_id,
        NoteTag.note_id.in_(note_ids),
        NoteTag.tag_id.in_(tag_ids),
    )
    # Only tags that actually lost an association are "touched" — resyncing
    # an untouched tag would match the per-item loop's skip behavior.
    touched_tag_ids = {row[0] for row in db.query(NoteTag.tag_id).filter(*assoc_filter).distinct().all()}
    removed = db.query(NoteTag).filter(*assoc_filter).delete(synchronize_session=False)

    if touched_tag_ids:
        sync_tag_cooccurrences_for_tags(db, touched_tag_ids, user_id)
        sync_skills_for_tags(db, touched_tag_ids, user_id)
    db.commit()
    # Same domain as bulk_tag_notes (#1522).
    invalidate_cache_groups("notes")
    return removed


def bulk_delete_notes(db: Session, note_ids: list[int], user_id: int = 1) -> int:
    """Batched ``delete_note`` for the bulk endpoint (#1520).

    One ``IN`` fetch with ``selectinload(Note.tags)``, set-level deletes for
    every table referencing ``notes.id`` (so nothing depends on DB-level FK
    cascades, matching the ORM cascade behaviour on every backend), a single
    aggregated XP revert, one co-occurrence resync over the union of touched
    tags, and one commit — instead of a note/tags/UserStats/config fetch and
    a commit per note. Returns the number of notes actually deleted.
    """
    if not note_ids:
        return 0
    notes = db.query(Note).options(selectinload(Note.tags)).filter(Note.user_id == user_id, Note.id.in_(note_ids)).all()
    if not notes:
        return 0
    deleted_ids = [n.id for n in notes]
    touched_tag_ids = {nt.tag_id for n in notes for nt in n.tags}

    # Revert the XP actually awarded over each note's lifetime to prevent XP
    # farming — reconciled per note against the XPEvent ledger (#1828)
    # instead of the flat ``note_created`` value: one UserStats read, one
    # ledger lookup (creation + note_edited awards), one ``note_deleted`` row
    # per note that had a recorded award, and a single clamped subtraction
    # (equivalent to the sequential per-note ``max(0, total - xp)`` updates).
    from models.gamification import UserStats, XPEvent

    # Row lock (#2138): same read-modify-write hazard as delete_note — the
    # aggregated revert must serialize against concurrent awards.
    stats = db.query(UserStats).filter(UserStats.user_id == user_id).with_for_update().first()
    if stats:
        awards = _note_xp_awards_by_note(db, set(deleted_ids), user_id)
        total_revert = sum(awards.values())
        if total_revert:
            stats.total_xp = max(0, stats.total_xp - total_revert)
            db.add_all(
                XPEvent(
                    user_id=user_id,
                    event_type="note_deleted",
                    xp=-xp,
                    metadata_json=f'{{"note_id": {nid}}}',
                )
                for nid, xp in awards.items()
            )
        _revoke_freeze_grants_by_note(db, set(deleted_ids), user_id)

    from models.github import GitHubItem
    from models.goal import Goal
    from models.sync_state import SyncState

    db.query(NoteLink).filter(
        NoteLink.source_note_id.in_(deleted_ids) | NoteLink.target_note_id.in_(deleted_ids)
    ).delete(synchronize_session=False)
    db.query(NoteTag).filter(NoteTag.note_id.in_(deleted_ids)).delete(synchronize_session=False)
    db.query(SyncState).filter(SyncState.note_id.in_(deleted_ids)).delete(synchronize_session=False)
    db.query(NoteEmbedding).filter(NoteEmbedding.note_id.in_(deleted_ids)).delete(synchronize_session=False)
    db.query(EmbeddingFailure).filter(EmbeddingFailure.note_id.in_(deleted_ids)).delete(synchronize_session=False)
    # ``ondelete="SET NULL"`` columns — nulled explicitly so the result holds
    # even where FK cascades are not enforced (e.g. the SQLite test harness).
    db.query(Goal).filter(Goal.note_id.in_(deleted_ids)).update({Goal.note_id: None}, synchronize_session=False)
    db.query(GitHubItem).filter(GitHubItem.note_id.in_(deleted_ids)).update(
        {GitHubItem.note_id: None}, synchronize_session=False
    )
    db.query(Note).filter(Note.user_id == user_id, Note.id.in_(deleted_ids)).delete(synchronize_session=False)
    # Tombstones for client-sync pulls (#2793) — one executemany INSERT in
    # the same transaction as the row deletes.
    from services.client_sync import ENTITY_NOTE, record_tombstones_bulk

    record_tombstones_bulk(db, entity_type=ENTITY_NOTE, entity_ids=deleted_ids, user_id=user_id)
    # The co-occurrence resync reads note_tags via raw SQL — flush the bulk
    # deletes first so it never recomputes from pre-delete rows (prod
    # sessions run with autoflush=False).
    db.flush()

    sync_tag_cooccurrences_for_tags(db, touched_tag_ids, user_id)
    db.commit()
    sync_skills_for_tags(db, touched_tag_ids, user_id)
    # Same domains as delete_note: note rows + a direct UserStats/XPEvent
    # write (the aggregated XP revert) instead of process_event (#1522).
    invalidate_cache_groups("notes", "gamification")
    return len(deleted_ids)


def accept_ai_tag(
    db: Session, note_id: int, tag_name: str, user_id: int = 1
) -> tuple[Tag | None, GamificationResult | None]:
    note = db.query(Note).filter(Note.id == note_id, Note.user_id == user_id).first()
    if note is None:
        return None, None
    # Goal files (managed objectives folder) are not notes.
    if is_objectives_vault_path(note.source_path, user_id):
        return None, None

    tag = get_or_create_tag(db, tag_name, user_id)
    existing = db.query(NoteTag).filter(NoteTag.note_id == note_id, NoteTag.tag_id == tag.id).first()
    if not existing:
        db.add(NoteTag(note_id=note.id, tag_id=tag.id, user_id=user_id))
        sync_tag_cooccurrences_for_tags(db, {tag.id}, user_id)

    gami = process_event(db, "tag_accepted_ai", {"note_id": note_id, "tag": tag_name}, user_id=user_id)
    db.commit()
    sync_skills_for_tags(db, {tag.id}, user_id)
    invalidate_cache_groups("notes")
    return tag, gami


def list_backlinks(db: Session, note_id: int, user_id: int = 1) -> list[Note]:
    return (
        db.query(Note)
        .join(NoteLink, NoteLink.source_note_id == Note.id)
        .options(selectinload(Note.tags).selectinload(NoteTag.tag))
        .filter(
            Note.user_id == user_id,
            NoteLink.user_id == user_id,
            NoteLink.target_note_id == note_id,
        )
        .all()
    )
