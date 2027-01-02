# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Agent tool execution for the ai-service agent layer (#2549, #2552).

The ai-service agent loop calls back into the api's
``/internal/agent-tools/{name}`` endpoints; every registered tool executes
here, inside the api, which owns all data access.

Tool kinds:

- ``read`` tools run immediately and return their payload — the agent can
  observe without any user interaction.
- ``write`` tools never mutate on the first call. They validate arguments,
  build a *dry-run preview* and persist an ``AgentAction`` row in
  ``pending`` state; the user-facing ``/agent-tools`` router confirms or
  rejects it. Only tools in the ``auto_confirm`` allowlist (agent-tools
  settings) execute writes directly — still fully audited.

Safety rails (#2552):

- Per-tool enable/disable + per-tool ``auto_confirm`` allowlist stored in
  ``system_config`` (key ``agent_tools``) — disabled tools fail closed.
- Every write lands an audit row: actor, tool, args *digest*, result.
- Integration tools reuse the routers' own scope gating — a missing Gmail
  or Google scope surfaces as ``reconsent_required``/403 and writes nothing.
- Executors that call async router/service functions run under
  ``asyncio.run`` — this module only ever executes inside the sync internal
  endpoint (threadpool) or ``asyncio.to_thread`` from the confirm router.

Schemas mirror ``ai-service/tool_registry.py`` (the contract the model
sees); the api re-validates arguments with per-tool pydantic models because
the internal caller's input is still untrusted model output.
"""

from __future__ import annotations

import asyncio
import contextvars
import datetime as _dt
import hashlib
import inspect
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from typing import Any, cast
from urllib.parse import urlencode

from fastapi import HTTPException
from models.agent_action import AgentAction
from models.calendar_task import CalendarTask, CalendarTaskPriority
from models.config import SystemConfig
from models.goal import Goal, GoalState, GoalTemporality
from models.note import Note, NoteTag
from models.personal_streaks import PersonalStreak
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import or_, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Result-size caps — the payload travels back into the model's context
# window, so keep each tool answer small and predictable.
_SEARCH_SNIPPET_CHARS = 300
_NOTE_CONTENT_CHARS = 4_000
_MAX_SEARCH_LIMIT = 25
_MAX_GOALS = 50
_MAX_LIST_LIMIT = 50
_MAX_TITLE = 500
_MAX_BODY = 20_000
_MAX_ID = 2**31 - 1
_RESULT_SUMMARY_CHARS = 2_000

# Pending confirmations expire — a stale dry-run must not execute days
# later against changed state.
PENDING_ACTION_TTL = timedelta(hours=24)

# Hard bound on the pending-confirmation queue: once full, the oldest
# unconfirmed rows resolve to ``expired`` so a stalled or runaway agent
# turn cannot stack unbounded confirmations.
_MAX_PENDING_ACTIONS = 50

_SETTINGS_KEY = "agent_tools"


# ── Argument models ────────────────────────────────────────────────────────


class SearchNotesArgs(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=5, ge=1, le=_MAX_SEARCH_LIMIT)


class GetNoteArgs(BaseModel):
    note_id: int = Field(ge=1, le=_MAX_ID)


class ListGoalsArgs(BaseModel):
    pass


class SemanticSearchNotesArgs(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=5, ge=1, le=_MAX_SEARCH_LIMIT)


class GetGoalContentArgs(BaseModel):
    goal_id: int = Field(ge=1, le=_MAX_ID)


class ListStreaksArgs(BaseModel):
    pass


class ListCalendarTasksArgs(BaseModel):
    # ``_dt.date`` — a field named ``date`` shadows the imported class in the
    # class namespace pydantic evaluates annotations against.
    date: _dt.date | None = None
    include_done: bool = True
    limit: int = Field(default=30, ge=1, le=_MAX_LIST_LIMIT)


class GithubRepoArgs(BaseModel):
    """``repo`` is the ``owner/name`` full name shown by github_list_repos."""

    repo: str = Field(min_length=3, max_length=200, pattern=r"^[\w.-]+/[\w.-]+$")


class GithubListReposArgs(BaseModel):
    limit: int = Field(default=20, ge=1, le=50)


class GithubListIssuesArgs(GithubRepoArgs):
    state: str = Field(default="open", pattern="^(open|closed|all)$")
    limit: int = Field(default=20, ge=1, le=50)


class GithubActivityArgs(BaseModel):
    pass


class GithubCreateIssueArgs(GithubRepoArgs):
    title: str = Field(min_length=1, max_length=500)
    body: str | None = Field(default=None, max_length=_MAX_BODY)
    labels: list[str] = Field(default_factory=list, max_length=20)


class GithubCommentIssueArgs(GithubRepoArgs):
    issue_number: int = Field(ge=1, le=_MAX_ID)
    body: str = Field(min_length=1, max_length=_MAX_BODY)


class GithubCloseIssueArgs(GithubRepoArgs):
    issue_number: int = Field(ge=1, le=_MAX_ID)


class GmailSearchArgs(BaseModel):
    query: str = Field(min_length=1, max_length=2048)
    max_results: int = Field(default=10, ge=1, le=50)
    account_id: int | None = Field(default=None, ge=1)


class GmailSendArgs(BaseModel):
    to: str = Field(min_length=3, max_length=4000)
    subject: str = Field(default="", max_length=500)
    body: str = Field(min_length=1, max_length=_MAX_BODY)
    cc: str | None = Field(default=None, max_length=4000)
    account_id: int | None = Field(default=None, ge=1)


class GmailArchiveArgs(BaseModel):
    message_id: str = Field(min_length=1, max_length=128)
    account_id: int | None = Field(default=None, ge=1)


class GcalListEventsArgs(BaseModel):
    start: datetime | None = None
    end: datetime | None = None
    calendar_id: str | None = Field(default=None, max_length=255)
    limit: int = Field(default=20, ge=1, le=_MAX_LIST_LIMIT)


class GcalCreateEventArgs(BaseModel):
    summary: str = Field(min_length=1, max_length=500)
    # ISO-8601 datetimes (``2026-01-05T09:00:00+01:00``) or dates for all-day.
    start: str = Field(min_length=8, max_length=64)
    end: str = Field(min_length=8, max_length=64)
    description: str | None = Field(default=None, max_length=5000)
    location: str | None = Field(default=None, max_length=500)
    calendar_id: str = Field(default="primary", max_length=255)


class GcalUpdateEventArgs(BaseModel):
    google_event_id: str = Field(min_length=1, max_length=255)
    calendar_id: str = Field(default="primary", max_length=255)
    summary: str | None = Field(default=None, min_length=1, max_length=500)
    start: str | None = Field(default=None, min_length=8, max_length=64)
    end: str | None = Field(default=None, min_length=8, max_length=64)
    description: str | None = Field(default=None, max_length=5000)
    location: str | None = Field(default=None, max_length=500)


class GcalDeleteEventArgs(BaseModel):
    google_event_id: str = Field(min_length=1, max_length=255)
    calendar_id: str = Field(default="primary", max_length=255)


class ContactsListArgs(BaseModel):
    query: str | None = Field(default=None, max_length=256)
    limit: int = Field(default=20, ge=1, le=50)


class ContactWriteArgs(BaseModel):
    given_name: str | None = Field(default=None, max_length=256)
    family_name: str | None = Field(default=None, max_length=256)
    unstructured_name: str | None = Field(default=None, max_length=512)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=64)


class ContactsCreateArgs(ContactWriteArgs):
    pass


class ContactsUpdateArgs(ContactWriteArgs):
    resource_name: str = Field(min_length=1, max_length=512)
    etag: str | None = Field(default=None, max_length=256)


class ContactsDeleteArgs(BaseModel):
    resource_name: str = Field(min_length=1, max_length=512)


class CreateNoteArgs(BaseModel):
    title: str = Field(min_length=1, max_length=_MAX_TITLE)
    content: str = Field(default="", max_length=_MAX_BODY)
    tags: list[str] = Field(default_factory=list, max_length=20)


class UpdateNoteArgs(BaseModel):
    note_id: int = Field(ge=1, le=_MAX_ID)
    title: str | None = Field(default=None, min_length=1, max_length=_MAX_TITLE)
    content: str | None = Field(default=None, max_length=_MAX_BODY)
    tags: list[str] | None = Field(default=None, max_length=20)


class CreateGoalArgs(BaseModel):
    title: str = Field(min_length=1, max_length=_MAX_TITLE)
    description: str = Field(default="", max_length=_MAX_BODY)
    target_value: float = Field(default=1.0, gt=0)
    temporality: str = Field(
        default="ONEOFF",
        pattern="^(DAILY|WEEKLY|MONTHLY|ANNUAL|ONEOFF)$",
    )


class UpdateGoalArgs(BaseModel):
    goal_id: int = Field(ge=1, le=_MAX_ID)
    title: str | None = Field(default=None, min_length=1, max_length=_MAX_TITLE)
    description: str | None = Field(default=None, max_length=_MAX_BODY)
    target_value: float | None = Field(default=None, gt=0)
    content: str | None = Field(default=None, max_length=_MAX_BODY)


class SetGoalStateArgs(BaseModel):
    goal_id: int = Field(ge=1, le=_MAX_ID)
    action: str = Field(pattern="^(complete|pause|resume|cancel)$")


class CheckinStreakArgs(BaseModel):
    streak_id: int = Field(ge=1, le=_MAX_ID)
    note: str = Field(default="", max_length=500)


class FreezeStreakArgs(BaseModel):
    streak_id: int = Field(ge=1, le=_MAX_ID)


class CreateCalendarTaskArgs(BaseModel):
    title: str = Field(min_length=1, max_length=_MAX_TITLE)
    date: _dt.date | None = None
    start_time: time | None = None
    end_time: time | None = None
    priority: str = Field(default="MEDIUM", pattern="^(LOW|MEDIUM|HIGH|URGENT)$")
    goal_id: int | None = Field(default=None, ge=1, le=_MAX_ID)
    description: str | None = Field(default=None, max_length=5000)


class CompleteCalendarTaskArgs(BaseModel):
    task_id: int = Field(ge=1, le=_MAX_ID)


class MobilePairingStatusArgs(BaseModel):
    pass


class MobileCreatePairingCodeArgs(BaseModel):
    pass


class SystemConnectivityHintsArgs(BaseModel):
    pass


# ── Tool registry ──────────────────────────────────────────────────────────
# TOOL_SPECS mirrors ai-service/tool_registry.py — keep both in sync.


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


_ID_PROP = {"type": "integer", "minimum": 1, "maximum": _MAX_ID}

TOOL_SPECS: dict[str, dict[str, Any]] = {
    # ── Domain reads (#2549, #2552) ──
    "search_notes": {
        "kind": "read",
        "description": (
            "Search the user's notes by title/content substring. "
            "Returns matching note ids, titles, short snippets and tags."
        ),
        "parameters": _obj(
            {
                "query": {"type": "string", "minLength": 1, "maxLength": 300},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_SEARCH_LIMIT},
            },
            ["query"],
        ),
        "args_model": SearchNotesArgs,
    },
    "get_note": {
        "kind": "read",
        "description": "Fetch a single note by id: title, (truncated) content and tags.",
        "parameters": _obj({"note_id": _ID_PROP}, ["note_id"]),
        "args_model": GetNoteArgs,
    },
    "semantic_search_notes": {
        "kind": "read",
        "description": (
            "Semantic search over the user's notes (embeddings, pgvector). "
            "Use for conceptual queries where keyword search fails."
        ),
        "parameters": _obj(
            {
                "query": {"type": "string", "minLength": 1, "maxLength": 500},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_SEARCH_LIMIT},
            },
            ["query"],
        ),
        "args_model": SemanticSearchNotesArgs,
    },
    "list_goals": {
        "kind": "read",
        "description": "List the user's goals (id, title, state, progress). No arguments.",
        "parameters": _obj({}),
        "args_model": ListGoalsArgs,
    },
    "get_goal_content": {
        "kind": "read",
        "description": "Read a goal's linked note/content document by goal id.",
        "parameters": _obj({"goal_id": _ID_PROP}, ["goal_id"]),
        "args_model": GetGoalContentArgs,
    },
    "list_streaks": {
        "kind": "read",
        "description": "List personal streaks with current/best counts and freeze balance.",
        "parameters": _obj({}),
        "args_model": ListStreaksArgs,
    },
    "list_calendar_tasks": {
        "kind": "read",
        "description": "List calendar/planner tasks, optionally for one date (YYYY-MM-DD).",
        "parameters": _obj(
            {
                "date": {"type": "string", "format": "date"},
                "include_done": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_LIST_LIMIT},
            }
        ),
        "args_model": ListCalendarTasksArgs,
    },
    # ── Integration reads (#2552) ──
    "github_list_repos": {
        "kind": "read",
        "description": "List the user's GitHub repositories (full_name for other github_* tools).",
        "parameters": _obj({"limit": {"type": "integer", "minimum": 1, "maximum": 50}}),
        "args_model": GithubListReposArgs,
    },
    "github_list_issues": {
        "kind": "read",
        "description": "List issues of a GitHub repo (owner/name).",
        "parameters": _obj(
            {
                "repo": {"type": "string", "minLength": 3, "maxLength": 200},
                "state": {"type": "string", "enum": ["open", "closed", "all"]},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            ["repo"],
        ),
        "args_model": GithubListIssuesArgs,
    },
    "github_activity": {
        "kind": "read",
        "description": "Summarize the user's recent GitHub activity (weekly contributions).",
        "parameters": _obj({}),
        "args_model": GithubActivityArgs,
    },
    "gmail_search": {
        "kind": "read",
        "description": "Search Gmail messages (Gmail query syntax). Returns ids, subjects, snippets.",
        "parameters": _obj(
            {
                "query": {"type": "string", "minLength": 1, "maxLength": 2048},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 50},
                "account_id": _ID_PROP,
            },
            ["query"],
        ),
        "args_model": GmailSearchArgs,
    },
    "gcal_list_events": {
        "kind": "read",
        "description": "List Google Calendar events in a window (ISO-8601 start/end).",
        "parameters": _obj(
            {
                "start": {"type": "string"},
                "end": {"type": "string"},
                "calendar_id": {"type": "string", "maxLength": 255},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_LIST_LIMIT},
            }
        ),
        "args_model": GcalListEventsArgs,
    },
    "contacts_list": {
        "kind": "read",
        "description": "List or search Google Contacts.",
        "parameters": _obj(
            {
                "query": {"type": "string", "maxLength": 256},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            }
        ),
        "args_model": ContactsListArgs,
    },
    # ── Domain writes (#2552) — dry-run + user confirmation ──
    "create_note": {
        "kind": "write",
        "description": ("Create a note in the user's vault. Requires user confirmation before anything is written."),
        "parameters": _obj(
            {
                "title": {"type": "string", "minLength": 1, "maxLength": _MAX_TITLE},
                "content": {"type": "string", "maxLength": _MAX_BODY},
                "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 20},
            },
            ["title"],
        ),
        "args_model": CreateNoteArgs,
    },
    "update_note": {
        "kind": "write",
        "description": "Update a note's title, content and/or tags. Requires user confirmation.",
        "parameters": _obj(
            {
                "note_id": _ID_PROP,
                "title": {"type": "string", "minLength": 1, "maxLength": _MAX_TITLE},
                "content": {"type": "string", "maxLength": _MAX_BODY},
                "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 20},
            },
            ["note_id"],
        ),
        "args_model": UpdateNoteArgs,
    },
    "create_goal": {
        "kind": "write",
        "description": ("Create a goal/objective (with its linked note). Requires user confirmation."),
        "parameters": _obj(
            {
                "title": {"type": "string", "minLength": 1, "maxLength": _MAX_TITLE},
                "description": {"type": "string", "maxLength": _MAX_BODY},
                "target_value": {"type": "number", "exclusiveMinimum": 0},
                "temporality": {
                    "type": "string",
                    "enum": ["DAILY", "WEEKLY", "MONTHLY", "ANNUAL", "ONEOFF"],
                },
            },
            ["title"],
        ),
        "args_model": CreateGoalArgs,
    },
    "update_goal": {
        "kind": "write",
        "description": ("Update a goal's fields or rewrite its content document. Requires user confirmation."),
        "parameters": _obj(
            {
                "goal_id": _ID_PROP,
                "title": {"type": "string", "minLength": 1, "maxLength": _MAX_TITLE},
                "description": {"type": "string", "maxLength": _MAX_BODY},
                "target_value": {"type": "number", "exclusiveMinimum": 0},
                "content": {"type": "string", "maxLength": _MAX_BODY},
            },
            ["goal_id"],
        ),
        "args_model": UpdateGoalArgs,
    },
    "set_goal_state": {
        "kind": "write",
        "description": ("Transition a goal: complete | pause | resume | cancel. Requires user confirmation."),
        "parameters": _obj(
            {
                "goal_id": _ID_PROP,
                "action": {"type": "string", "enum": ["complete", "pause", "resume", "cancel"]},
            },
            ["goal_id", "action"],
        ),
        "args_model": SetGoalStateArgs,
    },
    "checkin_streak": {
        "kind": "write",
        "description": "Record today's check-in for a personal streak. Requires user confirmation.",
        "parameters": _obj(
            {
                "streak_id": _ID_PROP,
                "note": {"type": "string", "maxLength": 500},
            },
            ["streak_id"],
        ),
        "args_model": CheckinStreakArgs,
    },
    "freeze_streak": {
        "kind": "write",
        "description": "Consume a streak freeze to protect today. Requires user confirmation.",
        "parameters": _obj({"streak_id": _ID_PROP}, ["streak_id"]),
        "args_model": FreezeStreakArgs,
    },
    "create_calendar_task": {
        "kind": "write",
        "description": ("Create a calendar/planner task (schedule focus time). Requires user confirmation."),
        "parameters": _obj(
            {
                "title": {"type": "string", "minLength": 1, "maxLength": _MAX_TITLE},
                "date": {"type": "string", "format": "date"},
                "start_time": {"type": "string", "description": "HH:MM local time"},
                "end_time": {"type": "string", "description": "HH:MM local time"},
                "priority": {"type": "string", "enum": ["LOW", "MEDIUM", "HIGH", "URGENT"]},
                "goal_id": _ID_PROP,
                "description": {"type": "string", "maxLength": 5000},
            },
            ["title"],
        ),
        "args_model": CreateCalendarTaskArgs,
    },
    "complete_calendar_task": {
        "kind": "write",
        "description": "Mark a calendar task done. Requires user confirmation.",
        "parameters": _obj({"task_id": _ID_PROP}, ["task_id"]),
        "args_model": CompleteCalendarTaskArgs,
    },
    # ── Integration writes (#2552) — scope-gated + confirmation ──
    "github_create_issue": {
        "kind": "write",
        "description": "Create a GitHub issue in owner/name. Requires user confirmation.",
        "parameters": _obj(
            {
                "repo": {"type": "string", "minLength": 3, "maxLength": 200},
                "title": {"type": "string", "minLength": 1, "maxLength": 500},
                "body": {"type": "string", "maxLength": _MAX_BODY},
                "labels": {"type": "array", "items": {"type": "string"}, "maxItems": 20},
            },
            ["repo", "title"],
        ),
        "args_model": GithubCreateIssueArgs,
    },
    "github_comment_issue": {
        "kind": "write",
        "description": "Comment on a GitHub issue. Requires user confirmation.",
        "parameters": _obj(
            {
                "repo": {"type": "string", "minLength": 3, "maxLength": 200},
                "issue_number": _ID_PROP,
                "body": {"type": "string", "minLength": 1, "maxLength": _MAX_BODY},
            },
            ["repo", "issue_number", "body"],
        ),
        "args_model": GithubCommentIssueArgs,
    },
    "github_close_issue": {
        "kind": "write",
        "description": "Close a GitHub issue. Requires user confirmation.",
        "parameters": _obj(
            {
                "repo": {"type": "string", "minLength": 3, "maxLength": 200},
                "issue_number": _ID_PROP,
            },
            ["repo", "issue_number"],
        ),
        "args_model": GithubCloseIssueArgs,
    },
    "gmail_send": {
        "kind": "write",
        "description": (
            "Send an email via Gmail. Requires user confirmation; fails "
            "closed when the send scope is missing (reconsent required)."
        ),
        "parameters": _obj(
            {
                "to": {"type": "string", "minLength": 3, "maxLength": 4000},
                "subject": {"type": "string", "maxLength": 500},
                "body": {"type": "string", "minLength": 1, "maxLength": _MAX_BODY},
                "cc": {"type": "string", "maxLength": 4000},
                "account_id": _ID_PROP,
            },
            ["to", "body"],
        ),
        "args_model": GmailSendArgs,
    },
    "gmail_archive": {
        "kind": "write",
        "description": "Archive a Gmail message (remove INBOX). Requires user confirmation.",
        "parameters": _obj(
            {
                "message_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "account_id": _ID_PROP,
            },
            ["message_id"],
        ),
        "args_model": GmailArchiveArgs,
    },
    "gcal_create_event": {
        "kind": "write",
        "description": (
            "Create a Google Calendar event. start/end are ISO-8601 "
            "datetimes (or YYYY-MM-DD for all-day). Requires user confirmation."
        ),
        "parameters": _obj(
            {
                "summary": {"type": "string", "minLength": 1, "maxLength": 500},
                "start": {"type": "string", "minLength": 8, "maxLength": 64},
                "end": {"type": "string", "minLength": 8, "maxLength": 64},
                "description": {"type": "string", "maxLength": 5000},
                "location": {"type": "string", "maxLength": 500},
                "calendar_id": {"type": "string", "maxLength": 255},
            },
            ["summary", "start", "end"],
        ),
        "args_model": GcalCreateEventArgs,
    },
    "gcal_update_event": {
        "kind": "write",
        "description": "Patch a Google Calendar event. Requires user confirmation.",
        "parameters": _obj(
            {
                "google_event_id": {"type": "string", "minLength": 1, "maxLength": 255},
                "calendar_id": {"type": "string", "maxLength": 255},
                "summary": {"type": "string", "minLength": 1, "maxLength": 500},
                "start": {"type": "string", "minLength": 8, "maxLength": 64},
                "end": {"type": "string", "minLength": 8, "maxLength": 64},
                "description": {"type": "string", "maxLength": 5000},
                "location": {"type": "string", "maxLength": 500},
            },
            ["google_event_id"],
        ),
        "args_model": GcalUpdateEventArgs,
    },
    "gcal_delete_event": {
        "kind": "write",
        "description": "Delete a Google Calendar event. Requires user confirmation.",
        "parameters": _obj(
            {
                "google_event_id": {"type": "string", "minLength": 1, "maxLength": 255},
                "calendar_id": {"type": "string", "maxLength": 255},
            },
            ["google_event_id"],
        ),
        "args_model": GcalDeleteEventArgs,
    },
    "contacts_create": {
        "kind": "write",
        "description": "Create a Google contact. Requires user confirmation.",
        "parameters": _obj(
            {
                "given_name": {"type": "string", "maxLength": 256},
                "family_name": {"type": "string", "maxLength": 256},
                "unstructured_name": {"type": "string", "maxLength": 512},
                "email": {"type": "string", "maxLength": 320},
                "phone": {"type": "string", "maxLength": 64},
            }
        ),
        "args_model": ContactsCreateArgs,
    },
    "contacts_update": {
        "kind": "write",
        "description": (
            "Update a Google contact (resource_name like 'people/c123'). "
            "Provided fields fully replace stored ones. Requires user confirmation."
        ),
        "parameters": _obj(
            {
                "resource_name": {"type": "string", "minLength": 1, "maxLength": 512},
                "given_name": {"type": "string", "maxLength": 256},
                "family_name": {"type": "string", "maxLength": 256},
                "unstructured_name": {"type": "string", "maxLength": 512},
                "email": {"type": "string", "maxLength": 320},
                "phone": {"type": "string", "maxLength": 64},
                "etag": {"type": "string", "maxLength": 256},
            },
            ["resource_name"],
        ),
        "args_model": ContactsUpdateArgs,
    },
    "contacts_delete": {
        "kind": "write",
        "description": "Delete a Google contact. Requires user confirmation.",
        "parameters": _obj(
            {"resource_name": {"type": "string", "minLength": 1, "maxLength": 512}},
            ["resource_name"],
        ),
        "args_model": ContactsDeleteArgs,
    },
    # ── Mobile device pairing (#2742, epic #2733) ──
    "mobile_pairing_status": {
        "kind": "read",
        "description": (
            "Report device-pairing state for mobile-app onboarding: whether "
            "pairing is available, the pending code and its expiry, the "
            "effective base URL the app could reach (public_url or the "
            "request-derived origin) and remote-access signals (share tunnel)."
        ),
        "parameters": _obj({}),
        "args_model": MobilePairingStatusArgs,
    },
    "mobile_create_pairing_code": {
        "kind": "write",
        "description": (
            "Mint a single-use mobile pairing code (10-minute TTL) for the "
            "companion app and return it with the joidy-pair://v1 pair_url "
            "for QR rendering. Credential-adjacent — requires user confirmation."
        ),
        "parameters": _obj({}),
        "args_model": MobileCreatePairingCodeArgs,
    },
    "system_connectivity_hints": {
        "kind": "read",
        "description": (
            "Best-effort remote-access signals for connectivity guidance: "
            "configured public_url, share-tunnel state and the effective base "
            "URL. Read-only hints — never mutates settings."
        ),
        "parameters": _obj({}),
        "args_model": SystemConnectivityHintsArgs,
    },
}


def list_tool_specs() -> list[dict[str, Any]]:
    """Tool specs in canonical {name, kind, description, parameters} form."""
    return [
        {
            "name": name,
            "kind": spec["kind"],
            "description": spec["description"],
            "parameters": spec["parameters"],
        }
        for name, spec in TOOL_SPECS.items()
    ]


# ── Settings (per-tool enable/disable + auto-confirm allowlist) ────────────


def _load_settings_row(db: Session) -> dict[str, Any]:
    row = db.query(SystemConfig).filter(SystemConfig.key == _SETTINGS_KEY).first()
    if row is None or not row.value:
        return {}
    try:
        data = json.loads(row.value)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def get_tool_settings(db: Session) -> dict[str, Any]:
    """Stored agent-tool settings: ``enabled`` map + ``auto_confirm`` list."""
    data = _load_settings_row(db)
    raw_enabled = data.get("enabled")
    raw_auto = data.get("auto_confirm")
    enabled = raw_enabled if isinstance(raw_enabled, dict) else {}
    auto = raw_auto if isinstance(raw_auto, list) else []
    return {"enabled": enabled, "auto_confirm": [n for n in auto if n in TOOL_SPECS]}


def save_tool_settings(
    db: Session,
    *,
    enabled: dict[str, bool] | None = None,
    auto_confirm: list[str] | None = None,
) -> dict[str, Any]:
    """Merge validated settings into the ``agent_tools`` system_config row."""
    data = _load_settings_row(db)
    if enabled is not None:
        raw = data.get("enabled")
        merged = dict(raw) if isinstance(raw, dict) else {}
        merged.update({k: bool(v) for k, v in enabled.items() if k in TOOL_SPECS})
        data["enabled"] = merged
    if auto_confirm is not None:
        # Only *write* tools can be auto-confirmed — reads never gate anyway.
        data["auto_confirm"] = [n for n in dict.fromkeys(auto_confirm) if TOOL_SPECS.get(n, {}).get("kind") == "write"]
    row = db.query(SystemConfig).filter(SystemConfig.key == _SETTINGS_KEY).first()
    if row is None:
        row = SystemConfig(key=_SETTINGS_KEY)
        db.add(row)
    row.value = json.dumps(data, ensure_ascii=False)
    db.commit()
    return get_tool_settings(db)


def is_tool_enabled(db: Session, name: str) -> bool:
    """Tools are enabled unless explicitly disabled — but a missing/unknown
    tool was already rejected upstream, so this only gates registered ones."""
    return bool(get_tool_settings(db)["enabled"].get(name, True))


def is_auto_confirmed(db: Session, name: str) -> bool:
    return name in get_tool_settings(db)["auto_confirm"]


# ── Shared helpers ─────────────────────────────────────────────────────────

# Request-derived origin for tools that build user-facing URLs (the mobile
# pairing QR payload, #2742). Populated per call from the *trusted* internal
# caller's forwarded ``client_origin`` / the confirm request's Origin header —
# model-produced arguments can never inject it.
_TOOL_REQUEST_ORIGIN: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "agent_tool_request_origin", default=None
)


def _escape_like(value: str) -> str:
    """Escape LIKE metacharacters so a model-supplied query is literal text."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _note_tags(note: Note) -> list[str]:
    return sorted(nt.tag.name for nt in note.tags if nt.tag)


def _snippet(content: str, query: str) -> str:
    """Small excerpt around the first match (or the head) of note content."""
    text = content or ""
    idx = text.lower().find(query.lower())
    if idx < 0:
        return text[:_SEARCH_SNIPPET_CHARS]
    start = max(0, idx - 60)
    return text[start : start + _SEARCH_SNIPPET_CHARS].strip()


def _jsonable(value: Any) -> Any:
    """Force a payload into JSON-safe types (dates, pydantic models, enums)."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def args_digest(args: dict[str, Any]) -> str:
    """SHA-256 (truncated) of canonical args — same scheme as ai-service."""
    try:
        canonical = json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError):
        canonical = repr(args)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _repo_parts(full_name: str) -> tuple[str, str]:
    owner, _, repo = full_name.partition("/")
    return owner, repo


def _run_executor(
    fn: Callable,
    db: Session,
    args: BaseModel,
    user_id: int,
    *,
    request_origin: str | None = None,
) -> dict[str, Any]:
    """Run an executor; async router/service calls get a private event loop.

    Callers are always sync contexts (threadpool endpoint or
    ``asyncio.to_thread``), so ``asyncio.run`` cannot collide with a running
    loop. HTTPException / reconsent errors map to closed error payloads —
    the write path must fail closed, never raise through. ``user_id`` is the
    requesting owner — integration executors act on that user's accounts.

    ``request_origin`` is exposed to executors through the
    ``_TOOL_REQUEST_ORIGIN`` contextvar for the duration of the call only.
    """
    token = _TOOL_REQUEST_ORIGIN.set(request_origin)
    try:
        result = fn(db, args, user_id)
        if inspect.isawaitable(result):

            async def _resolve() -> Any:
                return await result

            result = asyncio.run(_resolve())
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
        payload: dict[str, Any] = {"status": "error", "error": detail, "code": exc.status_code}
        if exc.status_code == 403:
            # Integration routers answer 403 exactly for missing OAuth scopes
            # (GmailReconsentRequired / *ReconsentRequired mapped upstream).
            payload["reconsent_required"] = True
        return payload
    except Exception:  # noqa: BLE001 — fail closed into a tool error
        # Log the details server-side but feed the model a generic message —
        # arbitrary exception text could leak internals into the transcript
        # (same posture as ai-service ``agent_loop``).
        logger.exception("[agent-tools] executor for args %s failed", type(args).__name__)
        return {"status": "error", "error": "tool execution failed"}
    finally:
        _TOOL_REQUEST_ORIGIN.reset(token)
    return _jsonable(result) if isinstance(result, (BaseModel, dict)) else {"result": result}


def _result(value: Any) -> dict[str, Any]:
    """Coerce a router-endpoint return (pydantic model/dict) into the
    ``dict[str, Any]`` tool-result contract — endpoint handlers are typed to
    their response models, so the cast stays in one place."""
    return cast(dict[str, Any], _jsonable(value))


# ── Read executors ─────────────────────────────────────────────────────────


def _tool_search_notes(db: Session, args: SearchNotesArgs, user_id: int = 1) -> dict[str, Any]:
    pattern = f"%{_escape_like(args.query)}%"
    notes = (
        db.query(Note)
        .outerjoin(NoteTag, NoteTag.note_id == Note.id)
        .filter(
            Note.user_id == user_id,
            or_(Note.title.ilike(pattern, escape="\\"), Note.content.ilike(pattern, escape="\\")),
        )
        .order_by(Note.updated_at.desc())
        .limit(args.limit)
        .all()
    )
    return {
        "notes": [
            {
                "id": n.id,
                "title": n.title,
                "snippet": _snippet(n.content, args.query),
                "tags": _note_tags(n),
            }
            for n in notes
        ],
        "count": len(notes),
    }


def _tool_get_note(db: Session, args: GetNoteArgs, user_id: int = 1) -> dict[str, Any]:
    note = db.query(Note).filter(Note.id == args.note_id, Note.user_id == user_id).first()
    if note is None:
        return {"error": "note not found", "note_id": args.note_id}
    content = note.content or ""
    return {
        "id": note.id,
        "title": note.title,
        "content": content[:_NOTE_CONTENT_CHARS],
        "truncated": len(content) > _NOTE_CONTENT_CHARS,
        "tags": _note_tags(note),
        "updated_at": note.updated_at.isoformat() if note.updated_at else None,
    }


async def _tool_semantic_search_notes(db: Session, args: SemanticSearchNotesArgs, user_id: int = 1) -> dict[str, Any]:
    """Embed the query via ai-service and run the pgvector scan (#353)."""
    from config import settings
    from routers.notes import _semantic_search_db
    from services.http_client import http_client, internal_headers

    async with http_client(timeout=30.0) as client:
        resp = await client.post(
            f"{settings.ai_service_url}/embed",
            json={"note_id": 0, "content": args.query, "include_vector": True, "persist": False},
            headers=internal_headers(),
        )
        resp.raise_for_status()
        embedding = resp.json().get("embedding")
    if not embedding:
        return {"results": [], "count": 0}
    return _semantic_search_db(db, embedding, 0.3, args.limit, user_id=user_id)


def _tool_list_goals(db: Session, args: ListGoalsArgs, user_id: int = 1) -> dict[str, Any]:
    goals = db.query(Goal).filter(Goal.user_id == user_id).order_by(Goal.created_at.desc()).limit(_MAX_GOALS).all()
    return {
        "goals": [
            {
                "id": g.id,
                "title": g.title,
                "state": g.state.value if isinstance(g.state, GoalState) else str(g.state),
                "current_value": g.current_value,
                "target_value": g.target_value,
            }
            for g in goals
        ],
        "count": len(goals),
    }


def _tool_get_goal_content(db: Session, args: GetGoalContentArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.goals import get_goal_content

    try:
        return _result(get_goal_content(args.goal_id, user_id, db))
    except HTTPException:
        return {"error": "goal not found", "goal_id": args.goal_id}


def _tool_list_streaks(db: Session, args: ListStreaksArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.personal_streaks import _streak_to_dict

    streaks = (
        db.query(PersonalStreak)
        .filter(PersonalStreak.user_id == user_id)
        .order_by(PersonalStreak.id.asc())
        .limit(_MAX_LIST_LIMIT)
        .all()
    )
    out = []
    for s in streaks:
        full = _streak_to_dict(s)
        out.append(
            {
                "id": s.id,
                "name": full.get("name"),
                "icon": full.get("icon"),
                "frequency": full.get("frequency"),
                "current_streak": full.get("current_streak"),
                "best_streak": full.get("best_streak"),
                "total_checkins": full.get("total_checkins"),
                "freeze_count": full.get("freeze_count"),
                "freeze_used": full.get("freeze_used"),
                "is_system": bool(getattr(s, "is_system", False)),
            }
        )
    return {"streaks": out, "count": len(out)}


def _tool_list_calendar_tasks(db: Session, args: ListCalendarTasksArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.calendar_tasks import _task_out

    query = (
        db.query(CalendarTask)
        .filter(CalendarTask.user_id == user_id)
        .order_by(CalendarTask.date.asc().nulls_last(), CalendarTask.id.asc())
    )
    if args.date is not None:
        query = query.filter(CalendarTask.date == args.date)
    if not args.include_done:
        query = query.filter(CalendarTask.done.is_(False))
    tasks = query.limit(args.limit).all()
    return {"tasks": [_jsonable(_task_out(t)) for t in tasks], "count": len(tasks)}


async def _tool_github_list_repos(db: Session, args: GithubListReposArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.github import list_repos

    return _result(await list_repos(per_page=args.limit, db=db, user_id=user_id))


async def _tool_github_list_issues(db: Session, args: GithubListIssuesArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.github import get_repo_issues

    owner, repo = _repo_parts(args.repo)
    return _result(await get_repo_issues(owner, repo, state=args.state, per_page=args.limit, db=db, user_id=user_id))


async def _tool_github_activity(db: Session, args: GithubActivityArgs, user_id: int = 1) -> dict[str, Any]:
    from services import github_service as ghs
    from services.github_activity import fetch_weekly_activity

    # Per-user credential (#2594) — stored OAuth grant wins, env token stays
    # the bootstrap-user fallback inside fetch_weekly_activity.
    token = await asyncio.to_thread(ghs.resolve_github_token, db, user_id)
    data = await fetch_weekly_activity(token=token, user_id=user_id)
    if data is None:
        return {"status": "unavailable", "error": "GitHub is not configured or unreachable"}
    # Keep the payload small for the context window.
    return {
        "login": data.get("login"),
        "weeks": (data.get("weeks") or [])[-4:],
        "extras": data.get("extras"),
    }


async def _tool_gmail_search(db: Session, args: GmailSearchArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.gmail import list_gmail_messages

    return _result(
        await list_gmail_messages(
            q=args.query,
            max_results=args.max_results,
            account_id=args.account_id,
            db=db,
            user=user_id,
        )
    )


def _tool_gcal_list_events(db: Session, args: GcalListEventsArgs, user_id: int = 1) -> dict[str, Any]:
    from services.google_calendar_service import get_cached_events

    events = get_cached_events(db, start=args.start, end=args.end, calendar_id=args.calendar_id, user_id=user_id)
    events = events[: args.limit]
    return {
        "events": [
            {
                "google_id": e.google_id,
                "calendar_id": e.calendar_id,
                "summary": e.summary,
                "start": e.start_at.isoformat() if e.start_at else None,
                "end": e.end_at.isoformat() if e.end_at else None,
                "all_day": e.all_day,
                "status": e.status,
                "location": e.location,
            }
            for e in events
        ],
        "count": len(events),
    }


async def _tool_contacts_list(db: Session, args: ContactsListArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.contacts import list_contacts

    return _result(
        await list_contacts(
            q=args.query,
            page_size=args.limit,
            db=db,
            user_id=user_id,
        )
    )


# ── Write executors ────────────────────────────────────────────────────────
# Each returns a compact result dict; previews live in _PREVIEW_BUILDERS.


def _tool_create_note(db: Session, args: CreateNoteArgs, user_id: int = 1) -> dict[str, Any]:
    from services.note_service import create_note

    note, _gami = create_note(
        db,
        title=args.title,
        content=args.content,
        tags=args.tags,
        source="joidy",
        source_path=None,
        user_id=user_id,
    )
    # source_path=None can never hit the objectives-folder skip sentinel —
    # guard anyway so a future skip path degrades to a tool error, not a 500.
    if note is None:
        return {"status": "error", "error": "note not created"}
    return {"note_id": note.id, "title": note.title}


def _tool_update_note(db: Session, args: UpdateNoteArgs, user_id: int = 1) -> dict[str, Any]:
    from services.note_service import update_note

    note, _gami = update_note(
        db,
        args.note_id,
        title=args.title,
        content=args.content,
        tags=args.tags,
        user_id=user_id,
    )
    if note is None:
        return {"status": "error", "error": "note not found", "note_id": args.note_id}
    return {"note_id": note.id, "title": note.title, "updated": True}


def _tool_create_goal(db: Session, args: CreateGoalArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.goals import GoalCreate, create_goal

    result = create_goal(
        GoalCreate(
            title=args.title,
            description=args.description,
            target_value=args.target_value,
            temporality=GoalTemporality(args.temporality),
        ),
        user_id,
        db,
    )
    return {"goal_id": result.get("id"), "title": result.get("title"), "state": result.get("state")}


def _tool_update_goal(db: Session, args: UpdateGoalArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.goals import GoalUpdate, update_goal

    result = update_goal(
        args.goal_id,
        GoalUpdate(
            title=args.title,
            description=args.description,
            target_value=args.target_value,
            content=args.content,
        ),
        user_id,
        db,
    )
    return {"goal_id": result.get("id"), "title": result.get("title"), "updated": True}


def _tool_set_goal_state(db: Session, args: SetGoalStateArgs, user_id: int = 1) -> dict[str, Any]:
    from fastapi import BackgroundTasks
    from routers.goals import GoalUpdate, complete_goal, pause_goal, resume_goal, update_goal

    if args.action == "complete":
        result = complete_goal(args.goal_id, BackgroundTasks(), user_id, db)
        goal = result.get("goal") or {}
    elif args.action == "pause":
        goal = pause_goal(args.goal_id, user_id, db)
    elif args.action == "resume":
        goal = resume_goal(args.goal_id, user_id, db)
    else:  # cancel
        goal = update_goal(args.goal_id, GoalUpdate(state=GoalState.CANCELLED), user_id, db)
    return {"goal_id": args.goal_id, "state": goal.get("state"), "action": args.action}


def _tool_checkin_streak(db: Session, args: CheckinStreakArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.personal_streaks import CheckInData, checkin

    result = checkin(args.streak_id, CheckInData(note=args.note), db, user_id)
    return {
        "streak_id": args.streak_id,
        "current_streak": result.get("current_streak"),
        "checked_in": True,
    }


def _tool_freeze_streak(db: Session, args: FreezeStreakArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.personal_streaks import use_freeze

    result = use_freeze(args.streak_id, db, user_id)
    return {
        "streak_id": args.streak_id,
        "freeze_used": result.get("freeze_used"),
        "freeze_count": result.get("freeze_count"),
    }


def _tool_create_calendar_task(db: Session, args: CreateCalendarTaskArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.calendar_tasks import CalendarTaskCreate, create_task

    result = create_task(
        CalendarTaskCreate(
            title=args.title,
            date=args.date,
            start_time=args.start_time,
            end_time=args.end_time,
            priority=CalendarTaskPriority(args.priority),
            goal_id=args.goal_id,
            description=args.description,
        ),
        user_id,
        db,
    )
    return _result(result)


def _tool_complete_calendar_task(db: Session, args: CompleteCalendarTaskArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.calendar_tasks import _get_or_404, toggle_done

    task = _get_or_404(db, args.task_id, user_id)
    if not task.done:  # already-done → leave it done (idempotent)
        result = toggle_done(args.task_id, user_id, db)
    else:
        from routers.calendar_tasks import _task_out

        result = _task_out(task)
    return _result(result)


async def _tool_github_create_issue(db: Session, args: GithubCreateIssueArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.github import CreateIssueRequest, create_issue

    owner, repo = _repo_parts(args.repo)
    return _result(
        await create_issue(
            owner,
            repo,
            CreateIssueRequest(title=args.title, body=args.body, labels=args.labels),
            db=db,
            user_id=user_id,
        )
    )


async def _tool_github_comment_issue(db: Session, args: GithubCommentIssueArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.github import CreateCommentRequest, add_comment

    owner, repo = _repo_parts(args.repo)
    return _result(
        await add_comment(owner, repo, args.issue_number, CreateCommentRequest(body=args.body), db=db, user_id=user_id)
    )


async def _tool_github_close_issue(db: Session, args: GithubCloseIssueArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.github import close_issue

    owner, repo = _repo_parts(args.repo)
    return _result(await close_issue(owner, repo, args.issue_number, db=db, user_id=user_id))


async def _tool_gmail_send(db: Session, args: GmailSendArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.gmail import GmailSendIn, send_gmail_message

    return _result(
        await send_gmail_message(
            GmailSendIn(to=args.to, subject=args.subject, body=args.body, cc=args.cc),
            account_id=args.account_id,
            db=db,
            user=user_id,
        )
    )


async def _tool_gmail_archive(db: Session, args: GmailArchiveArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.gmail import archive_gmail_message

    return _result(await archive_gmail_message(args.message_id, account_id=args.account_id, db=db, user=user_id))


async def _tool_gcal_create_event(db: Session, args: GcalCreateEventArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.google import GoogleEventWriteIn, google_calendar_create_event

    def _point(value: str) -> dict[str, str]:
        # Date-only → Google all-day shape; otherwise dateTime.
        return {"date": value} if len(value) == 10 else {"dateTime": value}

    return _result(
        await google_calendar_create_event(
            GoogleEventWriteIn(
                summary=args.summary,
                start=_point(args.start),
                end=_point(args.end),
                description=args.description,
                location=args.location,
                calendar_id=args.calendar_id,
            ),
            db=db,
            user_id=user_id,
        )
    )


async def _tool_gcal_update_event(db: Session, args: GcalUpdateEventArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.google import GoogleEventPatchIn, google_calendar_update_event

    patch: dict[str, Any] = {}
    if args.summary is not None:
        patch["summary"] = args.summary
    if args.start is not None:
        patch["start"] = {"date": args.start} if len(args.start) == 10 else {"dateTime": args.start}
    if args.end is not None:
        patch["end"] = {"date": args.end} if len(args.end) == 10 else {"dateTime": args.end}
    if args.description is not None:
        patch["description"] = args.description
    if args.location is not None:
        patch["location"] = args.location
    return _result(
        await google_calendar_update_event(
            args.google_event_id,
            GoogleEventPatchIn(**patch),
            calendar_id=args.calendar_id,
            db=db,
            user_id=user_id,
        )
    )


async def _tool_gcal_delete_event(db: Session, args: GcalDeleteEventArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.google import google_calendar_delete_event

    return _result(
        await google_calendar_delete_event(args.google_event_id, calendar_id=args.calendar_id, db=db, user_id=user_id)
    )


def _contact_write_in(args: ContactWriteArgs) -> Any:
    """Map flat agent args onto the router's ContactWriteIn model."""
    from routers.integrations.contacts import ContactEmailIn, ContactPhoneIn, ContactWriteIn

    emails = [ContactEmailIn(value=args.email)] if args.email else []
    phones = [ContactPhoneIn(value=args.phone)] if args.phone else []
    return ContactWriteIn(
        given_name=args.given_name,
        family_name=args.family_name,
        unstructured_name=args.unstructured_name,
        emails=emails,
        phones=phones,
        etag=getattr(args, "etag", None),
    )


async def _tool_contacts_create(db: Session, args: ContactsCreateArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.contacts import create_contact

    return _result(await create_contact(_contact_write_in(args), db=db, user_id=user_id))


async def _tool_contacts_update(db: Session, args: ContactsUpdateArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.contacts import update_contact

    return _result(await update_contact(args.resource_name, _contact_write_in(args), db=db, user_id=user_id))


async def _tool_contacts_delete(db: Session, args: ContactsDeleteArgs, user_id: int = 1) -> dict[str, Any]:
    from routers.integrations.contacts import delete_contact

    return _result(await delete_contact(args.resource_name, db=db, user_id=user_id))


# ── Mobile device pairing executors (#2742, epic #2733) ───────────────────
# Thin wrappers over the #2741 pairing surface — the tools expose the same
# service calls the /auth/pair endpoints use; they never reimplement code
# minting or redemption.


def _pairing_base_url(db: Session) -> str | None:
    """Effective base URL for the ``joidy-pair://`` payload.

    Mirrors the frontend's ``resolvePairingBase`` precedence: the configured
    ``public_url`` (reverse-proxied/tunneled deployments) wins; otherwise the
    request-derived origin forwarded by the chat/confirm layer (the same
    origin the browser used to reach the UI — the LAN case). ``None`` when
    neither is knowable server-side; the UI rebuilds the URI against its own
    origin then.
    """
    from services.collab_service import get_public_url

    public = (get_public_url(db) or "").strip().rstrip("/")
    if public:
        return public
    origin = (_TOOL_REQUEST_ORIGIN.get() or "").strip().rstrip("/")
    if origin.startswith(("http://", "https://")):
        return origin
    return None


def _pair_url(base: str, code: str) -> str:
    """``joidy-pair://v1?base=…&code=…`` — the #2741 QR contract the app parses."""
    return f"joidy-pair://v1?{urlencode({'base': base, 'code': code})}"


def _remote_access_signals(db: Session) -> dict[str, Any]:
    """Remote-access hints shared by both read tools — pure DB reads."""
    from services import share_tunnel

    tunnel = share_tunnel.tunnel_status(db)
    return {
        "public_url": tunnel["public_url"],
        "public_url_configured": bool(tunnel["public_url"]),
        "share_tunnel": {
            "enabled": tunnel["enabled"],
            "active": tunnel["active"],
            "runtime": tunnel["runtime"],
            "url": tunnel["url"],
        },
    }


def _tool_mobile_pairing_status(db: Session, args: MobilePairingStatusArgs, user_id: int = 1) -> dict[str, Any]:
    from services.auth_service import _effective_secret_key
    from services.pairing_service import get_pending_pairing

    result: dict[str, Any] = {
        "pairing_available": bool(_effective_secret_key()),
        "pending": False,
        "base_url": _pairing_base_url(db),
        "remote_access": _remote_access_signals(db),
    }
    pending = get_pending_pairing(db, user_id)
    if pending is not None:
        # Naive DateTime column stores UTC — reattach tz before serializing
        # (same contract as routers.pairing._aware_utc, #2730).
        expires_at = pending.expires_at.replace(tzinfo=UTC)
        result["pending"] = True
        result["code"] = pending.code
        result["expires_at"] = expires_at.isoformat()
        result["expires_in"] = max(0, int((expires_at - datetime.now(UTC)).total_seconds()))
    return result


def _tool_system_connectivity_hints(db: Session, args: SystemConnectivityHintsArgs, user_id: int = 1) -> dict[str, Any]:
    return {
        "base_url": _pairing_base_url(db),
        "request_origin": _TOOL_REQUEST_ORIGIN.get(),
        **_remote_access_signals(db),
    }


def _tool_mobile_create_pairing_code(
    db: Session, args: MobileCreatePairingCodeArgs, user_id: int = 1
) -> dict[str, Any]:
    from services.auth_service import _effective_secret_key
    from services.pairing_service import PAIRING_CODE_TTL_MINUTES, create_pairing_code

    if not _effective_secret_key():
        # Same guard as POST /auth/pair/start — no secret means no JWTs can be
        # minted on redeem, so the code would be a dead credential.
        return {"status": "error", "error": "server not configured for auth"}
    pairing = create_pairing_code(db, user_id)
    expires_at = pairing.expires_at.replace(tzinfo=UTC)
    base = _pairing_base_url(db)
    return {
        "code": pairing.code,
        "expires_in": max(0, int((expires_at - datetime.now(UTC)).total_seconds())),
        "expires_at": expires_at.isoformat(),
        "base": base,
        # The QR payload; None when no base URL is knowable — the UI rebuilds
        # it locally from `code` + `base` (resolvePairingBase precedence).
        "pair_url": _pair_url(base, pairing.code) if base else None,
        "ttl_minutes": PAIRING_CODE_TTL_MINUTES,
    }


ToolExecutor = Callable[[Session, Any, int], dict[str, Any]]

_TOOL_EXECUTORS: dict[str, Callable[..., Any]] = {
    "search_notes": _tool_search_notes,
    "get_note": _tool_get_note,
    "semantic_search_notes": _tool_semantic_search_notes,
    "list_goals": _tool_list_goals,
    "get_goal_content": _tool_get_goal_content,
    "list_streaks": _tool_list_streaks,
    "list_calendar_tasks": _tool_list_calendar_tasks,
    "github_list_repos": _tool_github_list_repos,
    "github_list_issues": _tool_github_list_issues,
    "github_activity": _tool_github_activity,
    "gmail_search": _tool_gmail_search,
    "gcal_list_events": _tool_gcal_list_events,
    "contacts_list": _tool_contacts_list,
    "create_note": _tool_create_note,
    "update_note": _tool_update_note,
    "create_goal": _tool_create_goal,
    "update_goal": _tool_update_goal,
    "set_goal_state": _tool_set_goal_state,
    "checkin_streak": _tool_checkin_streak,
    "freeze_streak": _tool_freeze_streak,
    "create_calendar_task": _tool_create_calendar_task,
    "complete_calendar_task": _tool_complete_calendar_task,
    "github_create_issue": _tool_github_create_issue,
    "github_comment_issue": _tool_github_comment_issue,
    "github_close_issue": _tool_github_close_issue,
    "gmail_send": _tool_gmail_send,
    "gmail_archive": _tool_gmail_archive,
    "gcal_create_event": _tool_gcal_create_event,
    "gcal_update_event": _tool_gcal_update_event,
    "gcal_delete_event": _tool_gcal_delete_event,
    "contacts_create": _tool_contacts_create,
    "contacts_update": _tool_contacts_update,
    "contacts_delete": _tool_contacts_delete,
    "mobile_pairing_status": _tool_mobile_pairing_status,
    "mobile_create_pairing_code": _tool_mobile_create_pairing_code,
    "system_connectivity_hints": _tool_system_connectivity_hints,
}


# ── Dry-run previews ───────────────────────────────────────────────────────
# What the confirmation card shows: a compact, human-readable description of
# the pending mutation. Previews only read — they never call external APIs.


def _preview_generic(args: BaseModel, summary: str) -> dict[str, Any]:
    return {"summary": summary, "arguments": _jsonable(args)}


def _preview_create_note(db: Session, args: CreateNoteArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Create note “{args.title}” ({len(args.content)} chars)")


def _preview_update_note(db: Session, args: UpdateNoteArgs, user_id: int = 1) -> dict[str, Any]:
    note = db.query(Note).filter(Note.id == args.note_id, Note.user_id == user_id).first()
    if note is None:
        raise HTTPException(status_code=404, detail="note not found")
    changed = [k for k in ("title", "content", "tags") if getattr(args, k) is not None]
    return {
        "summary": f"Update note #{note.id} “{note.title}” — fields: {', '.join(changed)}",
        "note_id": note.id,
        "current_title": note.title,
        "arguments": _jsonable(args),
    }


def _preview_create_goal(db: Session, args: CreateGoalArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Create goal “{args.title}” (target {args.target_value:g}, {args.temporality})")


def _goal_or_404(db: Session, goal_id: int, user_id: int = 1) -> Goal:
    goal = db.query(Goal).filter(Goal.id == goal_id, Goal.user_id == user_id).first()
    if goal is None:
        raise HTTPException(status_code=404, detail="goal not found")
    return goal


def _preview_update_goal(db: Session, args: UpdateGoalArgs, user_id: int = 1) -> dict[str, Any]:
    goal = _goal_or_404(db, args.goal_id, user_id)
    changed = [k for k in ("title", "description", "target_value", "content") if getattr(args, k) is not None]
    return {
        "summary": f"Update goal #{goal.id} “{goal.title}” — fields: {', '.join(changed)}",
        "goal_id": goal.id,
        "current_title": goal.title,
        "arguments": _jsonable(args),
    }


def _preview_set_goal_state(db: Session, args: SetGoalStateArgs, user_id: int = 1) -> dict[str, Any]:
    goal = _goal_or_404(db, args.goal_id, user_id)
    return {
        "summary": f"{args.action.capitalize()} goal #{goal.id} “{goal.title}”",
        "goal_id": goal.id,
        "current_state": str(goal.state),
        "arguments": _jsonable(args),
    }


def _streak_or_404(db: Session, streak_id: int, user_id: int = 1) -> PersonalStreak:
    streak = db.query(PersonalStreak).filter(PersonalStreak.id == streak_id, PersonalStreak.user_id == user_id).first()
    if streak is None:
        raise HTTPException(status_code=404, detail="streak not found")
    return streak


def _preview_checkin_streak(db: Session, args: CheckinStreakArgs, user_id: int = 1) -> dict[str, Any]:
    streak = _streak_or_404(db, args.streak_id, user_id)
    return {
        "summary": f"Check in streak #{streak.id} “{streak.name}” for today",
        "streak_id": streak.id,
        "arguments": _jsonable(args),
    }


def _preview_freeze_streak(db: Session, args: FreezeStreakArgs, user_id: int = 1) -> dict[str, Any]:
    streak = _streak_or_404(db, args.streak_id, user_id)
    return {
        "summary": f"Use a freeze on streak #{streak.id} “{streak.name}”",
        "streak_id": streak.id,
        "freezes_available": (streak.freeze_count or 0) - (streak.freeze_used or 0),
        "arguments": _jsonable(args),
    }


def _preview_create_calendar_task(db: Session, args: CreateCalendarTaskArgs, user_id: int = 1) -> dict[str, Any]:
    when = args.date.isoformat() if args.date else "unscheduled"
    if args.start_time:
        when += f" {args.start_time.strftime('%H:%M')}"
    return _preview_generic(args, f"Create task “{args.title}” — {when}")


def _preview_complete_calendar_task(db: Session, args: CompleteCalendarTaskArgs, user_id: int = 1) -> dict[str, Any]:
    task = db.query(CalendarTask).filter(CalendarTask.id == args.task_id, CalendarTask.user_id == user_id).first()
    if task is None:
        raise HTTPException(status_code=404, detail="task not found")
    return {
        "summary": f"Complete task #{task.id} “{task.title}”",
        "task_id": task.id,
        "arguments": _jsonable(args),
    }


def _preview_github_create_issue(db: Session, args: GithubCreateIssueArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Create GitHub issue in {args.repo}: “{args.title}”")


def _preview_github_comment_issue(db: Session, args: GithubCommentIssueArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Comment on {args.repo}#{args.issue_number}")


def _preview_github_close_issue(db: Session, args: GithubCloseIssueArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Close {args.repo}#{args.issue_number}")


def _preview_gmail_send(db: Session, args: GmailSendArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Send email to {args.to} — “{args.subject}”")


def _preview_gmail_archive(db: Session, args: GmailArchiveArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Archive Gmail message {args.message_id}")


def _preview_gcal_create(db: Session, args: GcalCreateEventArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Create calendar event “{args.summary}” {args.start} → {args.end}")


def _preview_gcal_update(db: Session, args: GcalUpdateEventArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Update calendar event {args.google_event_id}")


def _preview_gcal_delete(db: Session, args: GcalDeleteEventArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Delete calendar event {args.google_event_id}")


def _preview_contacts_create(db: Session, args: ContactsCreateArgs, user_id: int = 1) -> dict[str, Any]:
    name = args.unstructured_name or " ".join(p for p in (args.given_name, args.family_name) if p)
    return _preview_generic(args, f"Create contact “{name or args.email or '?'}”")


def _preview_contacts_update(db: Session, args: ContactsUpdateArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Update contact {args.resource_name}")


def _preview_contacts_delete(db: Session, args: ContactsDeleteArgs, user_id: int = 1) -> dict[str, Any]:
    return _preview_generic(args, f"Delete contact {args.resource_name}")


def _preview_mobile_create_pairing_code(
    db: Session, args: MobileCreatePairingCodeArgs, user_id: int = 1
) -> dict[str, Any]:
    from services.pairing_service import PAIRING_CODE_TTL_MINUTES

    return {
        "summary": f"Generate a mobile pairing code (single-use, {PAIRING_CODE_TTL_MINUTES}-minute expiry)",
        # Surface where the QR will point so the confirmation card can show it.
        "base_url": _pairing_base_url(db),
        "arguments": _jsonable(args),
    }


_PREVIEW_BUILDERS: dict[str, Callable[[Session, Any, int], dict[str, Any]]] = {
    "create_note": _preview_create_note,
    "update_note": _preview_update_note,
    "create_goal": _preview_create_goal,
    "update_goal": _preview_update_goal,
    "set_goal_state": _preview_set_goal_state,
    "checkin_streak": _preview_checkin_streak,
    "freeze_streak": _preview_freeze_streak,
    "create_calendar_task": _preview_create_calendar_task,
    "complete_calendar_task": _preview_complete_calendar_task,
    "github_create_issue": _preview_github_create_issue,
    "github_comment_issue": _preview_github_comment_issue,
    "github_close_issue": _preview_github_close_issue,
    "gmail_send": _preview_gmail_send,
    "gmail_archive": _preview_gmail_archive,
    "gcal_create_event": _preview_gcal_create,
    "gcal_update_event": _preview_gcal_update,
    "gcal_delete_event": _preview_gcal_delete,
    "contacts_create": _preview_contacts_create,
    "contacts_update": _preview_contacts_update,
    "contacts_delete": _preview_contacts_delete,
    "mobile_create_pairing_code": _preview_mobile_create_pairing_code,
}


# ── Pending-action lifecycle (#2552) ───────────────────────────────────────


def _request_id() -> str | None:
    try:
        from middleware.correlation_id import get_correlation_id

        return get_correlation_id() or None
    except Exception:
        return None


def serialize_action(row: AgentAction) -> dict[str, Any]:
    """Public shape of an AgentAction — audit listing + confirmation cards."""
    return {
        "id": row.id,
        "tool": row.tool,
        "args_digest": row.args_digest,
        "preview": row.preview,
        "status": row.status,
        "auto_confirmed": row.auto_confirmed,
        "result_summary": row.result_summary,
        "error": row.error,
        "actor": row.actor,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
    }


def _expire_stale_pending(db: Session) -> None:
    """Resolve pending rows past their confirmation window to ``expired``.

    Called lazily at read time so dead approvals never render as actionable
    in the UI. Naive UTC cutoff matches the ``DateTime`` (tz-less) columns.
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    db.execute(
        update(AgentAction)
        .where(
            AgentAction.status == AgentAction.STATUS_PENDING,
            AgentAction.created_at < now - PENDING_ACTION_TTL,
        )
        .values(
            status=AgentAction.STATUS_EXPIRED,
            resolved_at=now,
            error="confirmation window expired",
        )
    )
    db.commit()


def list_actions(db: Session, status: str | None = None, limit: int = 50, user_id: int = 1) -> list[dict[str, Any]]:
    """Audit listing scoped to the owner — other users' actions never leak."""
    _expire_stale_pending(db)
    query = (
        db.query(AgentAction)
        .filter(AgentAction.user_id == user_id)
        .order_by(AgentAction.created_at.desc(), AgentAction.id.desc())
    )
    if status:
        query = query.filter(AgentAction.status == status)
    return [serialize_action(r) for r in query.limit(max(1, min(limit, 200))).all()]


def pending_actions(db: Session, user_id: int = 1) -> list[dict[str, Any]]:
    return list_actions(db, status=AgentAction.STATUS_PENDING, user_id=user_id)


def _find_pending_duplicate(db: Session, tool: str, digest: str, user_id: int) -> AgentAction | None:
    """Same tool + same args already awaiting confirmation → reuse its row.

    Dedupe is per-user: identical calls from different accounts stage
    independent confirmations (#2552).
    """
    return (
        db.query(AgentAction)
        .filter(
            AgentAction.user_id == user_id,
            AgentAction.tool == tool,
            AgentAction.args_digest == digest,
            AgentAction.status == AgentAction.STATUS_PENDING,
        )
        .order_by(AgentAction.id.desc())
        .first()
    )


def _enforce_pending_cap(db: Session, user_id: int) -> None:
    """Expire the oldest pending rows once the confirmation queue is full.

    Called before a new pending row is inserted, so the queue stays under
    ``_MAX_PENDING_ACTIONS`` — newest pending always wins. The cap applies
    per user (#2552): a runaway turn on one account cannot evict another
    account's pending confirmations.
    """
    stale = (
        db.query(AgentAction)
        .filter(
            AgentAction.user_id == user_id,
            AgentAction.status == AgentAction.STATUS_PENDING,
        )
        .order_by(AgentAction.created_at.desc(), AgentAction.id.desc())
        .offset(_MAX_PENDING_ACTIONS - 1)
        .all()
    )
    if not stale:
        return
    now = datetime.now(UTC).replace(tzinfo=None)
    for row in stale:
        row.status = AgentAction.STATUS_EXPIRED
        row.resolved_at = now
        row.error = "pending action cap reached"
    db.commit()


def _create_pending(
    db: Session, name: str, parsed_args: BaseModel, preview: dict[str, Any], user_id: int
) -> AgentAction:
    raw_args = _jsonable(parsed_args)
    digest = args_digest(raw_args)
    existing = _find_pending_duplicate(db, name, digest, user_id)
    if existing is not None:
        return existing
    _enforce_pending_cap(db, user_id)
    row = AgentAction(
        user_id=user_id,
        tool=name,
        arguments=raw_args,
        args_digest=digest,
        preview=preview,
        status=AgentAction.STATUS_PENDING,
        actor="agent",
        request_id=_request_id(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _summarize(result: dict[str, Any]) -> str:
    text = json.dumps(result, ensure_ascii=False, default=str)
    return text[:_RESULT_SUMMARY_CHARS]


def _execute_write(
    db: Session,
    name: str,
    parsed_args: BaseModel,
    user_id: int,
    *,
    request_origin: str | None = None,
) -> dict[str, Any]:
    return _run_executor(_TOOL_EXECUTORS[name], db, parsed_args, user_id, request_origin=request_origin)


def confirm_actions(
    db: Session,
    action_ids: list[int],
    *,
    actor: str = "user",
    user_id: int = 1,
    request_origin: str | None = None,
) -> list[dict[str, Any]]:
    """Execute pending actions in id order — one user confirmation can batch
    several writes ("create goal + schedule focus time" = one approval).

    Each action resolves independently: expired/rejected/already-done rows are
    reported, never re-executed.
    """
    results: list[dict[str, Any]] = []
    for action_id in action_ids:
        # Owner filter: a foreign user's action id reports not_found — the
        # id itself does not leak the row's existence (#2552).
        row = db.query(AgentAction).filter(AgentAction.id == action_id, AgentAction.user_id == user_id).first()
        if row is None:
            results.append({"id": action_id, "status": "error", "error": "not_found"})
            continue
        if row.status != AgentAction.STATUS_PENDING:
            results.append({"id": action_id, "status": "already_resolved", "resolved_as": row.status})
            continue

        # Atomic claim: the conditional UPDATE is the real gate — two
        # concurrent confirms cannot both observe ``pending``. The loser
        # matches 0 rows and reports already_resolved instead of
        # double-executing the write (e.g. gmail_send twice). ``user_id`` is
        # in the WHERE as defense-in-depth: the claim can never touch a
        # foreign owner's row (#2552).
        claimed = cast(
            CursorResult,
            db.execute(
                update(AgentAction)
                .where(
                    AgentAction.id == action_id,
                    AgentAction.user_id == user_id,
                    AgentAction.status == AgentAction.STATUS_PENDING,
                )
                .values(status=AgentAction.STATUS_EXECUTING)
            ),
        )
        db.commit()  # publish the claim before running the write
        if claimed.rowcount != 1:
            db.refresh(row)
            results.append({"id": action_id, "status": "already_resolved", "resolved_as": row.status})
            continue

        # Lazy expiry — a stale preview must not mutate current state.
        if row.created_at and datetime.now(UTC) - row.created_at.replace(tzinfo=UTC) > PENDING_ACTION_TTL:
            row.status = AgentAction.STATUS_EXPIRED
            row.resolved_at = datetime.now(UTC)
            row.error = "confirmation window expired"
            db.commit()
            results.append({"id": action_id, "status": "error", "error": "expired"})
            continue

        name = row.tool
        spec = TOOL_SPECS.get(name)
        if spec is None or spec["kind"] != "write":
            row.status = AgentAction.STATUS_FAILED
            row.error = "unknown or non-write tool"
            row.resolved_at = datetime.now(UTC)
            db.commit()
            results.append({"id": action_id, "status": "error", "error": "unknown_tool"})
            continue
        if not is_tool_enabled(db, name):
            row.status = AgentAction.STATUS_FAILED
            row.error = "tool disabled"
            row.resolved_at = datetime.now(UTC)
            db.commit()
            results.append({"id": action_id, "status": "error", "error": "tool_disabled"})
            continue
        try:
            parsed = spec["args_model"].model_validate(row.arguments or {})
        except ValidationError as exc:
            row.status = AgentAction.STATUS_FAILED
            row.error = "stored arguments no longer validate"
            row.resolved_at = datetime.now(UTC)
            db.commit()
            results.append(
                {
                    "id": action_id,
                    "status": "error",
                    "error": "invalid_args",
                    "details": exc.errors(include_url=False)[:5],
                }
            )
            continue

        row.actor = actor
        try:
            # Execute as the row's owner so integration tools act on the
            # account that staged the action. ``request_origin`` is the
            # confirming request's Origin — tools that build user-facing
            # URLs (mobile pairing QR, #2742) resolve their base from it.
            result = _execute_write(db, name, parsed, row.user_id, request_origin=request_origin)
        except Exception:  # noqa: BLE001 — a claimed row must never dangle in ``executing``
            logger.exception("[agent-tools] write executor for %s failed", name)
            db.rollback()
            row.actor = actor
            row.status = AgentAction.STATUS_FAILED
            row.error = "tool execution failed"
            row.resolved_at = datetime.now(UTC)
            db.commit()
            results.append({"id": action_id, "status": "error", "error": "tool execution failed"})
            continue
        if isinstance(result, dict) and result.get("status") == "error":
            row.status = AgentAction.STATUS_FAILED
            row.error = str(result.get("error") or "execution failed")[:2000]
            row.resolved_at = datetime.now(UTC)
            db.commit()
            results.append({"id": action_id, "status": "error", **result})
            continue
        row.status = AgentAction.STATUS_EXECUTED
        row.result_summary = _summarize(result)
        row.resolved_at = datetime.now(UTC)
        db.commit()
        results.append({"id": action_id, "status": "executed", "result": result})
    return results


def reject_action(db: Session, action_id: int, *, actor: str = "user", user_id: int = 1) -> dict[str, Any] | None:
    """Reject a pending action — owner-scoped so a user cannot reject (or even
    observe) another account's staged write (#2552)."""
    row = db.query(AgentAction).filter(AgentAction.id == action_id, AgentAction.user_id == user_id).first()
    if row is None:
        return None
    if row.status == AgentAction.STATUS_PENDING:
        row.status = AgentAction.STATUS_REJECTED
        row.actor = actor
        row.resolved_at = datetime.now(UTC)
        db.commit()
    return serialize_action(row)


# ── Entry point (internal endpoint) ────────────────────────────────────────


def execute_tool(
    db: Session,
    name: str,
    arguments: dict[str, Any],
    user_id: int = 1,
    *,
    request_origin: str | None = None,
) -> dict[str, Any]:
    """Validate arguments and run a registered tool.

    Read tools execute immediately. Write tools dry-run into a pending
    ``AgentAction`` (or execute directly when allowlisted via
    ``auto_confirm``). ``user_id`` scopes the staged action and every
    owner-aware executor to the requesting user — it is asserted by the
    trusted internal caller, never taken from model arguments (#2552).

    ``request_origin`` is the browser origin the internal caller observed —
    forwarded out-of-band (like ``user_id``, never a model argument) so tools
    that build user-facing URLs resolve the same base the UI would (#2742).

    Raises ``KeyError`` for an unregistered name (router → 404) and
    ``pydantic.ValidationError`` for bad arguments (router → 422) so the
    ai-service loop gets a clean signal to feed back to the model.
    ``user_id`` scopes every query to the requesting owner (#2591) — it is
    asserted by the trusted internal caller, never by the model.
    """
    spec = TOOL_SPECS[name]
    parsed_args = spec["args_model"].model_validate(arguments)

    if not is_tool_enabled(db, name):
        return {"status": "error", "error": "tool disabled by settings", "tool": name, "code": 403}

    if spec["kind"] == "read":
        return _run_executor(_TOOL_EXECUTORS[name], db, parsed_args, user_id, request_origin=request_origin)

    # Write path — auto-confirm allowlist executes directly (still audited).
    if is_auto_confirmed(db, name):
        result = _execute_write(db, name, parsed_args, user_id, request_origin=request_origin)
        row = AgentAction(
            user_id=user_id,
            tool=name,
            arguments=_jsonable(parsed_args),
            args_digest=args_digest(_jsonable(parsed_args)),
            status=(
                AgentAction.STATUS_EXECUTED
                if not (isinstance(result, dict) and result.get("status") == "error")
                else AgentAction.STATUS_FAILED
            ),
            auto_confirmed=True,
            actor="agent(auto-confirm)",
            request_id=_request_id(),
            resolved_at=datetime.now(UTC),
        )
        if row.status == AgentAction.STATUS_FAILED:
            row.error = str(result.get("error"))[:2000]
        else:
            row.result_summary = _summarize(result)
        db.add(row)
        db.commit()
        return {"status": "executed", "action_id": row.id, "auto_confirmed": True, "result": result}

    # Default: dry-run + pending confirmation.
    token = _TOOL_REQUEST_ORIGIN.set(request_origin)
    try:
        preview = _PREVIEW_BUILDERS[name](db, parsed_args, user_id)
    except HTTPException as exc:
        return {"status": "error", "error": str(exc.detail), "code": exc.status_code, "tool": name}
    finally:
        _TOOL_REQUEST_ORIGIN.reset(token)
    row = _create_pending(db, name, parsed_args, preview, user_id)
    return {
        "status": "pending_confirmation",
        "action_id": row.id,
        "tool": name,
        "preview": preview,
    }
