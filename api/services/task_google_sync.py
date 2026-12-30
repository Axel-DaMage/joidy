"""Publish joidy calendar tasks to Google Calendar.

Every scheduled task (``date`` set) is mirrored to the user's primary
calendar as a single event titled after the task — timed when
``start_time`` is set, all-day otherwise — colored with the Google palette
entry closest to the task's own color (or its priority when no custom color
is set). Done tasks render transparent. Google Tasks were considered but
rejected: the OAuth flow only holds ``tasks.readonly`` and Tasks never
appear in the calendar grid anyway.

The mirror is one-directional (joidy → Google) and never breaks task CRUD.
Each change is flagged ``google_sync_pending`` before Google is contacted and
unflagged once it lands, so whatever fails (Google down, revoked token)
waits for ``flush_pending``: it runs right after reconnecting and on every
periodic calendar sync. Deleted tasks queue their event id in
``google_event_deletions``. ``google_event_id`` tracks the remote copy; a 404
on patch means the remote event is gone and a fresh one is created.
"""

import asyncio
import hashlib
import logging
import threading
from datetime import datetime, timedelta
from typing import Any

import httpx
from database import SessionLocal
from models.calendar_task import CalendarTask, CalendarTaskPriority
from models.google_calendar_sync import GoogleCalendarSyncState
from models.google_event_deletion import GoogleEventDeletion
from services import google_calendar_service as gcs
from services import google_service as gs
from services.google_token_service import get_stored_token, get_valid_access_token
from services.timezone_utils import get_user_tz
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

PUBLISH_CALENDAR_ID = "primary"

# Fallback when the task has no parseable custom color — joidy priorities
# mapped onto the closest Google palette entries.
_PRIORITY_COLOR_ID = {
    CalendarTaskPriority.LOW: "8",  # Graphite
    CalendarTaskPriority.MEDIUM: "9",  # Blueberry
    CalendarTaskPriority.HIGH: "6",  # Tangerine
    CalendarTaskPriority.URGENT: "11",  # Tomato
}


def task_color_id(task: CalendarTask) -> str:
    """Google ``colorId`` closest to the task's joidy color/priority."""
    if task.color:
        cid = gcs.nearest_color_id(task.color)
        if cid:
            return cid
    return _PRIORITY_COLOR_ID.get(task.priority, "8")


def _event_payload(task: CalendarTask) -> dict[str, Any]:
    """Event resource for ``task``.

    A task with ``start_time`` publishes a TIMED event: ``dateTime`` +
    ``timeZone`` (the configured user zone) anchor the naive local times —
    flattening it to all-day used to drop the schedule and, worse, a push
    triggered by re-linking ``google_event_id`` clobbered the timed event
    the frontend had just created (#2483). Timeless tasks stay all-day;
    Google's ``end.date`` is exclusive so it rolls to the next day. Tasks
    carry ``end_time > start_time`` (the API rejects the rest), so the naive
    combine is safe — there is no overnight concept. A missing ``end_time``
    defaults to one hour, matching the editor's ``googleWindow``.
    """
    if task.date is None:
        raise ValueError("cannot build event payload for an undated task")
    event: dict[str, Any] = {
        "summary": task.title,
        "colorId": task_color_id(task),
        "transparency": "transparent" if task.done else "opaque",
    }
    if task.start_time:
        start = datetime.combine(task.date, task.start_time)
        end = datetime.combine(task.date, task.end_time) if task.end_time else start + timedelta(hours=1)
        tz = get_user_tz().key
        event["start"] = {"dateTime": start.isoformat(), "timeZone": tz}
        event["end"] = {"dateTime": end.isoformat(), "timeZone": tz}
    else:
        event["start"] = {"date": task.date.isoformat()}
        event["end"] = {"date": (task.date + timedelta(days=1)).isoformat()}
    if task.description:
        event["description"] = task.description
    if task.location:
        event["location"] = task.location
    if task.attendees:
        guests = gcs._google_attendees(task.attendees.split(","))
        if guests:
            event["attendees"] = guests
    return event


async def _access_token(db: Session) -> str | None:
    try:
        return await get_valid_access_token(db)
    except Exception:  # token refresh failures must not break CRUD
        logger.warning("[google] Best-effort task publish: token unavailable", exc_info=True)
        return None


def _is_gone(exc: httpx.HTTPStatusError) -> bool:
    return exc.response.status_code in (404, 410)


def _is_rejected(exc: Exception) -> bool:
    """Google refused this particular payload; sending it again cannot help."""
    if not isinstance(exc, httpx.HTTPStatusError):
        return False
    code = exc.response.status_code
    return 400 <= code < 500 and code not in (401, 403, 408, 429)


def _new_event_id(task: CalendarTask) -> str:
    """Stable id for the task's event (Google accepts ``[a-v0-9]``).

    Retrying a create whose response was lost then hits 409 instead of
    leaving a duplicate in the calendar.
    """
    seed = f"{task.id}:{task.created_at.isoformat()}"
    return "jd" + hashlib.sha256(seed.encode()).hexdigest()[:40]


async def _create(token: str, task: CalendarTask, payload: dict[str, Any]) -> str | None:
    event_id = _new_event_id(task)
    try:
        created = await gs.create_event(token, PUBLISH_CALENDAR_ID, {**payload, "id": event_id})
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 409:
            raise
        # Already created by an earlier attempt, or deleted in Google (deleted
        # ids stay reserved): bring it to the current state.
        try:
            await gs.patch_event(token, PUBLISH_CALENDAR_ID, event_id, {**payload, "status": "confirmed"})
            return event_id
        except httpx.HTTPStatusError as patch_exc:
            if not _is_gone(patch_exc):
                raise
        created = await gs.create_event(token, PUBLISH_CALENDAR_ID, payload)
    return created.get("id") if isinstance(created, dict) else None


async def _delete_remote(token: str, event_id: str) -> None:
    try:
        await gs.delete_event(token, PUBLISH_CALENDAR_ID, event_id)
    except httpx.HTTPStatusError as exc:
        if not _is_gone(exc):
            raise


async def _push(db: Session, token: str, task_id: int) -> None:
    """Send the task's current state to Google and clear its pending flag.

    The row stays locked during the request so an edit and a flush running at
    the same time cannot leave the older version in Google.
    """
    task = db.query(CalendarTask).filter(CalendarTask.id == task_id).populate_existing().with_for_update().one_or_none()
    if task is None:
        return
    try:
        if task.date is None:
            event_id = _remote_id(task)
            if event_id:
                await _delete_remote(token, event_id)
            task.google_event_id = None
        else:
            payload = _event_payload(task)
            patched = False
            if task.google_event_id:
                try:
                    await gs.patch_event(token, PUBLISH_CALENDAR_ID, task.google_event_id, payload)
                    patched = True
                except httpx.HTTPStatusError as exc:
                    if not _is_gone(exc):
                        raise
            if not patched:
                task.google_event_id = await _create(token, task, payload)
            # Published again: an older queued deletion of this event is void.
            db.query(GoogleEventDeletion).filter(GoogleEventDeletion.google_event_id == task.google_event_id).delete()
        task.google_sync_pending = False
        db.commit()
    except Exception as exc:
        db.rollback()
        if not _is_rejected(exc):
            raise
        logger.warning("[google] Google rejected task %s, not retrying", task_id, exc_info=True)
        db.query(CalendarTask).filter(CalendarTask.id == task_id).update({"google_sync_pending": False})
        db.commit()


def _remote_id(task: CalendarTask) -> str | None:
    """Event to delete upstream. A pending task without id may still have one:
    its create can have succeeded with the response lost."""
    return task.google_event_id or (_new_event_id(task) if task.google_sync_pending else None)


def _is_mirroring(db: Session) -> bool:
    """Google is, or was, linked. Without this, connecting for the first time
    would upload the user's whole task history."""
    return get_stored_token(db) is not None or db.query(GoogleCalendarSyncState.id).first() is not None


async def _sync_async(db: Session, task: CalendarTask) -> None:
    token = await _access_token(db)
    if not token:
        return
    try:
        await _push(db, token, task.id)
    except Exception:
        logger.warning("[google] Task %s not published, queued for retry", task.id, exc_info=True)


def queue_sync(db: Session, task: CalendarTask) -> bool:
    """Flag ``task`` for mirroring inside the caller's transaction (#2356).

    No commit here: the flag must land in the same commit as the mutation
    that triggered it, so a failure between the two cannot leave the task
    changed but unqueued. Returns True when the flag was set; the push itself
    runs post-commit via ``push_task``, and whatever stays flagged is retried
    by ``flush_pending``.
    """
    try:
        if (task.date is None and not _remote_id(task)) or not _is_mirroring(db):
            return False
        task.google_sync_pending = True
        return True
    except Exception:
        logger.exception("[google] Failed to queue task %s for sync", task.id)
        return False


def push_task(db: Session, task: CalendarTask) -> None:
    """Post-commit, best-effort push of a task flagged by ``queue_sync`` (#2356).

    A crash or Google failure here only leaves the flag set —
    ``flush_pending`` retries it. No-op when the task was never queued, so
    callers pay no extra queries on the unlinked-Google path.
    """
    if not task.google_sync_pending:
        return
    try:
        asyncio.run(_sync_async(db, task))
    except Exception:
        logger.exception("[google] Task publish crashed for task %s", task.id)


def sync_task(db: Session, task: CalendarTask) -> None:
    """Queue ``task`` (with its own commit) and push it — standalone wrapper.

    Request paths flag with ``queue_sync`` inside their own transaction and
    push post-commit via ``push_task`` (#2356); this wrapper preserves the
    old flag-then-push behavior for standalone callers.
    """
    try:
        if queue_sync(db, task):
            db.commit()
            asyncio.run(_sync_async(db, task))
    except Exception:
        logger.exception("[google] Task publish crashed for task %s", task.id)


async def _unpublish_async(db: Session, event_id: str) -> bool:
    token = await _access_token(db)
    if not token:
        return False
    await _delete_remote(token, event_id)
    return True


def unpublish_task(db: Session, task: CalendarTask) -> None:
    """Remove the mirrored Google event for ``task``, or queue its deletion.

    The queued row is committed by the caller together with its own change.
    """
    event_id = _remote_id(task)
    if not event_id:
        return
    try:
        deleted = asyncio.run(_unpublish_async(db, event_id))
    except Exception:
        logger.warning("[google] Event of task %s not deleted, queued for retry", task.id, exc_info=True)
        deleted = False
    if not deleted:
        db.merge(GoogleEventDeletion(google_event_id=event_id))
    task.google_event_id = None
    task.google_sync_pending = False


# Keeps one flush well inside the worker's 60s request timeout.
FLUSH_BATCH = 50


async def _flush_async(db: Session, limit: int) -> int:
    token = await _access_token(db)
    if not token:
        return 0
    done = 0
    try:
        # Deletions first: a republished task can reuse the id being deleted.
        for row in db.query(GoogleEventDeletion).order_by(GoogleEventDeletion.created_at).limit(limit).all():
            try:
                await _delete_remote(token, row.google_event_id)
            except httpx.HTTPStatusError as exc:
                if not _is_rejected(exc):
                    raise
                logger.warning("[google] Google rejected deleting %s, not retrying", row.google_event_id)
            db.delete(row)
            db.commit()
            done += 1
        pending = (
            db.query(CalendarTask.id)
            .filter(CalendarTask.google_sync_pending.is_(True))
            .order_by(CalendarTask.date, CalendarTask.id)
            .limit(limit - done)
            .all()
        )
        for (task_id,) in pending:
            await _push(db, token, task_id)
            done += 1
    except Exception:
        # Google is unreachable again: the rest stays queued.
        db.rollback()
        logger.warning("[google] Pending sync interrupted after %d change(s)", done, exc_info=True)
    return done


def pending_count(db: Session) -> int:
    tasks = db.query(CalendarTask).filter(CalendarTask.google_sync_pending.is_(True)).count()
    return tasks + db.query(GoogleEventDeletion).count()


def flush_pending(db: Session, limit: int = FLUSH_BATCH) -> int:
    """Send queued changes to Google; returns how many went through.

    Runs its own event loop: call it from a worker thread.
    """
    if not pending_count(db):
        return 0
    done = asyncio.run(_flush_async(db, limit))
    if done:
        logger.info("[google] Sent %d pending calendar change(s)", done)
    return done


def _flush_all() -> None:
    try:
        with SessionLocal() as db:
            while flush_pending(db) == FLUSH_BATCH:
                pass
    except Exception:
        logger.exception("[google] Pending sync after connecting failed")


# Strong references to in-flight background flushes (#2355). A bare
# create_task result can be garbage-collected before it completes, and an
# unawaited flush would be killed mid-write on SIGTERM — tracking keeps
# them alive until done callbacks release them and lets
# aclose_pending_sync() drain them during lifespan shutdown. The lock
# guards the sets because flush_in_background() may also run on an anyio
# threadpool thread (no running loop → thread fallback below).
_background: set[asyncio.Task[None]] = set()
_background_threads: set[threading.Thread] = set()
_background_lock = threading.Lock()


def _on_flush_task_done(task: asyncio.Task[None]) -> None:
    """Release the completed flush's strong ref and surface its exception."""
    with _background_lock:
        _background.discard(task)
    try:
        exc = task.exception()
    except asyncio.CancelledError:
        return
    if exc is not None:
        logger.error(
            "[google] Background sync flush failed",
            exc_info=(type(exc), exc, exc.__traceback__),
        )


def _flush_all_thread() -> None:
    """Thread entry point for the no-running-loop fallback; self-releases."""
    try:
        _flush_all()
    finally:
        with _background_lock:
            _background_threads.discard(threading.current_thread())


def flush_in_background() -> None:
    """Drain the queue without delaying the request that just connected Google.

    Schedules onto the running loop when there is one. Called from a sync
    or anyio-threadpool context with no running loop, a bare
    ``asyncio.create_task`` would raise RuntimeError — fall back to a
    daemon thread instead (#2355). Both paths are tracked so lifespan
    shutdown can drain them.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        task = loop.create_task(asyncio.to_thread(_flush_all))
        with _background_lock:
            _background.add(task)
        task.add_done_callback(_on_flush_task_done)
        return
    thread = threading.Thread(
        target=_flush_all_thread,
        name="google-sync-flush",
        daemon=True,
    )
    with _background_lock:
        _background_threads.add(thread)
    thread.start()


async def aclose_pending_sync(timeout: float = 15.0) -> None:
    """Drain in-flight background flushes during shutdown (#2355).

    Called from the app lifespan teardown so a SIGTERM does not kill a
    flush mid-write against Google/DB: tracked tasks are awaited with a
    bound so a wedged flush cannot stall shutdown either. Fallback
    threads cannot be cancelled, so they are joined with the same bound.
    """
    with _background_lock:
        tasks = [t for t in _background if not t.done()]
        threads = [t for t in _background_threads if t.is_alive()]
    if tasks:
        _, pending = await asyncio.wait(tasks, timeout=timeout)
        if pending:
            for task in pending:
                task.cancel()
            logger.warning(
                "[google] Sync flush drain timed out with %d task(s) still in flight",
                len(pending),
            )
    for thread in threads:
        await asyncio.to_thread(thread.join, timeout)
        if thread.is_alive():
            logger.warning("[google] Sync flush thread still running after shutdown drain")
