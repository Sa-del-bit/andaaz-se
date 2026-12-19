"""Add nullable servings_text and servings_source_refs columns to recipes.

Revision ID: 0005_phase5c_recipe_servings
Revises: 0004_phase5_recipe_synthesis
Create Date: 2026-12-19 15:10:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_phase5c_recipe_servings"
down_revision: Union[str, Sequence[str], None] = "0004_phase5_recipe_synthesis"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("recipes", schema=None) as batch_op:
        batch_op.add_column(sa.Column("servings_text", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("servings_source_refs", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("recipes", schema=None) as batch_op:
        batch_op.drop_column("servings_source_refs")
        batch_op.drop_column("servings_text")
