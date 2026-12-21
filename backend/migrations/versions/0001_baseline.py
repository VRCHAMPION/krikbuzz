"""Baseline: establishes the migration history. Feature phases add tables on top of it.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-21
"""

from collections.abc import Sequence

revision: str = "0001_baseline"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """No tables yet; domain tables arrive with their features."""


def downgrade() -> None:
    """Nothing to undo."""
