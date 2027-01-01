# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

"""purge goal-file notes imported by the vault watcher

Revision ID: fb1c2d3e4f5a
Revises: z0a1b2c3d4e5
Create Date: 2026-02-14 00:00:00.000000

Goal files under the managed objectives folder (``VAULT_OBJECTIVES_FOLDER``,
default ``Objetivos/``) carry ``joidy_managed: true`` — a marker the vault
watcher deliberately did NOT skip (daily notes share it), so every goal file
was imported as a regular note and duplicated the Goal record in the notes
tree, the dashboard recents and search.

The code now keeps goal files out of the notes domain entirely (create-side
skip + not-found guards in ``note_service``). This migration removes the
rows the old behavior produced: a note is a goal-file note when its
``source_path`` equals, or ends with ``/<goal.source_path>``, a goal's
stored vault-relative path (e.g. ``/vault/Objetivos/12_x.md`` or a legacy
host-domain spelling ending the same way). Matching on the goal row —
not on the configured folder name — keeps the purge correct for
installations that renamed the folder.

Dependent rows are deleted/relocated explicitly (same order the ORM's
``bulk_delete_notes`` uses) so the migration never relies on DB-level FK
actions being present.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "fb1c2d3e4f5a"
down_revision: str | None = "z0a1b2c3d4e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Notes whose source_path points at a file a Goal row owns. ``goals``
# stores the vault-relative path (``Objetivos/12_x.md``); notes store the
# canonical container domain (``/vault/Objetivos/12_x.md``) or a legacy host
# path — both end in ``/<goal.source_path>``. The suffix is compared with
# ``substr`` instead of LIKE so ``_``/``%`` inside a goal's stored path can
# never over-match as LIKE wildcards.
_GOAL_NOTE_IDS_SQL = """
    SELECT n.id FROM notes n WHERE EXISTS (
        SELECT 1 FROM goals g
        WHERE g.source_path IS NOT NULL
          AND g.user_id = n.user_id
          AND (
              n.source_path = g.source_path
              OR substr(n.source_path, length(n.source_path) - length(g.source_path)) = '/' || g.source_path
          )
    )
"""

_GOAL_NOTE_IDS = sa.text(_GOAL_NOTE_IDS_SQL).columns(id=sa.Integer).scalar_subquery()


def upgrade() -> None:
    # WARNING — irreversible data loss: this data migration DELETEs notes
    # and their dependent rows. downgrade() cannot restore them, but they
    # carry no user data that the Goal row + vault file do not already own.
    #
    # Join/link/state tables first (they FK to notes.id with CASCADE where
    # the constraint exists — explicit deletes keep the migration correct on
    # every backend), then the SET-NULL referrers, then the notes.
    notes = sa.table("notes", sa.column("id"))
    note_links = sa.table("note_links", sa.column("source_note_id"), sa.column("target_note_id"))
    op.execute(
        sa.delete(note_links).where(
            sa.or_(
                note_links.c.source_note_id.in_(_GOAL_NOTE_IDS),
                note_links.c.target_note_id.in_(_GOAL_NOTE_IDS),
            )
        )
    )
    for table_name in (
        "note_tags",
        "sync_state",
        "note_embeddings",
        "embedding_failures",
        "note_shares",
    ):
        table = sa.table(table_name, sa.column("note_id"))
        op.execute(sa.delete(table).where(table.c.note_id.in_(_GOAL_NOTE_IDS)))

    # ``ondelete="SET NULL"`` columns — nulled explicitly so the result
    # holds even where FK actions are not enforced.
    for table_name in ("goals", "github_items", "calendar_tasks", "focus_sessions"):
        table = sa.table(table_name, sa.column("note_id"))
        op.execute(sa.update(table).where(table.c.note_id.in_(_GOAL_NOTE_IDS)).values(note_id=None))

    op.execute(sa.delete(notes).where(notes.c.id.in_(_GOAL_NOTE_IDS)))


def downgrade() -> None:
    # IRREVERSIBLE: the deleted note rows cannot be restored. They were
    # watcher imports of files the Goal model owns — the vault watcher
    # cannot regenerate them either, because goal files are no longer
    # imported as notes at all. Schema state only.
    pass
