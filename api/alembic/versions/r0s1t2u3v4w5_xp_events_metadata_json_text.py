"""xp_events.metadata_json VARCHAR(500) -> Text

Revision ID: r0s1t2u3v4w5
Revises: q9r0s1t2u3v4
Create Date: 2026-12-27 13:00:00.000000

Issue #2141 — ``metadata_json`` was ``VARCHAR(500)`` but callers serialize
arbitrary event metadata into it: a ``calendar_task_completed`` event carrying
a max-length 500-char ``CalendarTask.title`` plus JSON keys/escaping lands
above 500 chars, so Postgres raised ``StringDataRightTruncation``
(``DataError``) at flush and the task-completion request 500ed. Widening to
``TEXT`` removes the artificial bound; the column keeps its NOT NULL.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "r0s1t2u3v4w5"
down_revision: str | None = "q9r0s1t2u3v4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "xp_events",
        "metadata_json",
        existing_type=sa.String(length=500),
        type_=sa.Text(),
        existing_nullable=False,
    )


def downgrade() -> None:
    # Truncate to the old bound first so narrowing cannot fail on rows that
    # were only writable under TEXT.
    op.execute(sa.text("UPDATE xp_events SET metadata_json = left(metadata_json, 500)"))
    op.alter_column(
        "xp_events",
        "metadata_json",
        existing_type=sa.Text(),
        type_=sa.String(length=500),
        existing_nullable=False,
    )
