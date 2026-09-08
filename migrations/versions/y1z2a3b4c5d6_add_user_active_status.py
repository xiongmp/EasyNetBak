"""add user active status

Revision ID: y1z2a3b4c5d6
Revises: x5y6z7a8b9c0
Create Date: 2026-09-08 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "y1z2a3b4c5d6"
down_revision: Union[str, Sequence[str], None] = "x5y6z7a8b9c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "user" not in inspector.get_table_names():
        return

    columns = {column["name"] for column in inspector.get_columns("user")}
    if "is_active" not in columns:
        with op.batch_alter_table("user", schema=None) as batch_op:
            batch_op.add_column(
                sa.Column(
                    "is_active",
                    sa.Boolean(),
                    server_default=sa.text("true"),
                    nullable=False,
                )
            )

    op.execute(sa.text('UPDATE "user" SET is_active = :active WHERE is_active IS NULL').bindparams(active=True))

    indexes = {index["name"] for index in sa.inspect(bind).get_indexes("user")}
    if "ix_user_is_active" not in indexes:
        with op.batch_alter_table("user", schema=None) as batch_op:
            batch_op.create_index("ix_user_is_active", ["is_active"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "user" not in inspector.get_table_names():
        return

    columns = {column["name"] for column in inspector.get_columns("user")}
    if "is_active" not in columns:
        return

    with op.batch_alter_table("user", schema=None) as batch_op:
        indexes = {index["name"] for index in inspector.get_indexes("user")}
        if "ix_user_is_active" in indexes:
            batch_op.drop_index("ix_user_is_active")
        batch_op.drop_column("is_active")
