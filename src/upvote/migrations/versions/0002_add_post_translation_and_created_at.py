"""Add a translated title and a UTC creation time to posts."""

from datetime import datetime

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _original_table() -> sa.Table:
    return sa.Table(
        "posts",
        sa.MetaData(),
        sa.Column("reddit_id", sa.Text(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("comment_count", sa.Integer(), nullable=False),
    )


def _new_columns() -> tuple[sa.Column[str], sa.Column[datetime]]:
    return (
        sa.Column("translated_title", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.func.current_timestamp(),
        ),
    )


def upgrade() -> None:
    # SQLite needs to rebuild the table to add a non-constant default.
    copy_from = _original_table() if op.get_context().as_sql else None
    with op.batch_alter_table("posts", recreate="always", copy_from=copy_from) as batch:
        for column in _new_columns():
            batch.add_column(column)


def downgrade() -> None:
    copy_from = None
    if op.get_context().as_sql:
        copy_from = _original_table()
        for column in _new_columns():
            copy_from.append_column(column)
    with op.batch_alter_table("posts", recreate="always", copy_from=copy_from) as batch:
        batch.drop_column("translated_title")
        batch.drop_column("created_at")
