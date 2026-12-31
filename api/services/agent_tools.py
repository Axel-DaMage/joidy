# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Agent tool execution for the ai-service agent layer (#2549).

The ai-service agent loop calls back into the api's
``/internal/agent-tools/{name}`` endpoints; every registered tool is a
*read-only* DB query. No tool here writes to the DB or the vault — the agent
layer gets observation, never mutation.

Schemas mirror ``ai-service/tool_registry.py`` (the contract the model sees);
the api re-validates arguments with per-tool pydantic models because the
internal caller's input is still untrusted model output.
"""

from collections.abc import Callable
from typing import Any

from models.goal import Goal, GoalState
from models.note import Note, NoteTag
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

# Result-size caps — the payload travels back into the model's context
# window, so keep each tool answer small and predictable.
_SEARCH_SNIPPET_CHARS = 300
_NOTE_CONTENT_CHARS = 4_000
_MAX_SEARCH_LIMIT = 25
_MAX_GOALS = 50


class SearchNotesArgs(BaseModel):
    query: str = Field(min_length=1, max_length=300)
    limit: int = Field(default=5, ge=1, le=_MAX_SEARCH_LIMIT)


class GetNoteArgs(BaseModel):
    note_id: int = Field(ge=1)


class ListGoalsArgs(BaseModel):
    pass


TOOL_SPECS: dict[str, dict[str, Any]] = {
    "search_notes": {
        "description": (
            "Search the user's notes by title/content substring. "
            "Returns matching note ids, titles, short snippets and tags."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 300},
                "limit": {"type": "integer", "minimum": 1, "maximum": _MAX_SEARCH_LIMIT},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "args_model": SearchNotesArgs,
    },
    "get_note": {
        "description": "Fetch a single note by id: title, (truncated) content and tags.",
        "parameters": {
            "type": "object",
            "properties": {
                "note_id": {"type": "integer", "minimum": 1},
            },
            "required": ["note_id"],
            "additionalProperties": False,
        },
        "args_model": GetNoteArgs,
    },
    "list_goals": {
        "description": "List the user's goals (id, title, state, progress). No arguments.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "args_model": ListGoalsArgs,
    },
}


def list_tool_specs() -> list[dict[str, Any]]:
    """Tool specs in canonical {name, description, parameters} form."""
    return [
        {"name": name, "description": spec["description"], "parameters": spec["parameters"]}
        for name, spec in TOOL_SPECS.items()
    ]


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


def _tool_list_goals(db: Session, args: ListGoalsArgs, user_id: int = 1) -> dict[str, Any]:
    goals = (
        # Goals stay unscoped until #2592 adds Goal.user_id.
        db.query(Goal).order_by(Goal.created_at.desc()).limit(_MAX_GOALS).all()
    )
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


ToolExecutor = Callable[[Session, Any, int], dict[str, Any]]

_TOOL_EXECUTORS: dict[str, ToolExecutor] = {
    "search_notes": _tool_search_notes,
    "get_note": _tool_get_note,
    "list_goals": _tool_list_goals,
}


def execute_tool(db: Session, name: str, arguments: dict[str, Any], user_id: int = 1) -> dict[str, Any]:
    """Validate arguments and run a registered read tool.

    Raises ``KeyError`` for an unregistered name (router → 404) and
    ``pydantic.ValidationError`` for bad arguments (router → 422) so the
    ai-service loop gets a clean signal to feed back to the model.
    ``user_id`` scopes every query to the requesting owner (#2591) — it is
    asserted by the trusted internal caller, never by the model.
    """
    spec = TOOL_SPECS[name]
    parsed_args = spec["args_model"].model_validate(arguments)
    return _TOOL_EXECUTORS[name](db, parsed_args, user_id)
