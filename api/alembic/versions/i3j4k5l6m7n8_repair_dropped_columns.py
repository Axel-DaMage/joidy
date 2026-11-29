"""self-heal drifted DBs that missed the e7f8a9b0c1d2 column drops

Revision ID: i3j4k5l6m7n8
Revises: h2i3j4k5l6m7
Create Date: 2026-11-29 00:00:00.000000

During the multi-head window (Nov 27-28) three parallel branches were merged
under ``h2i3j4k5l6m7``. Live databases that ran ``alembic upgrade head``
while the heads were split could end up stamped at ``h2i3j4k5l6m7`` — or at
a head that later merged into it — **without** ever executing
``e7f8a9b0c1d2``, which drops the write-only columns
``notes.is_embedded``, ``note_tags.confidence`` and ``note_tags.source``.

For those drifted DBs ``alembic upgrade head`` is a no-op (they are already
"at head"), so nothing ever repairs them — while the ORM no longer writes
``is_embedded`` and the column is ``NOT NULL`` without a default, turning
every ``POST /notes`` into an IntegrityError → 500 (#1718).

This migration is deliberately idempotent: ``DROP COLUMN IF EXISTS`` is a
no-op on healthy databases that applied ``e7f8a9b0c1d2`` and actually drops
the columns on drifted ones. The downgrade is intentionally a no-op: the
canonical restore lives in ``e7f8a9b0c1d2.downgrade()``, which re-adds the
same columns unconditionally — restoring them here as well would raise
``DuplicateColumn`` on any full ``downgrade base`` / round-trip (CI runs
``upgrade head → downgrade base → upgrade head``).
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "i3j4k5l6m7n8"
down_revision: str | None = "h2i3j4k5l6m7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE notes DROP COLUMN IF EXISTS is_embedded")
    op.execute("ALTER TABLE note_tags DROP COLUMN IF EXISTS confidence")
    op.execute("ALTER TABLE note_tags DROP COLUMN IF EXISTS source")


def downgrade() -> None:
    # No-op: ``e7f8a9b0c1d2.downgrade()`` unconditionally re-adds these
    # columns — restoring them here too fails with DuplicateColumn on a
    # downgrade base round-trip. Databases that drifted past ``e7f8a9b0c1d2``
    # never ran its upgrade, so a downgrade through this revision leaves the
    # pre-migration state either way.
    pass
