"""Phase 15: retention audit trail.

Revision ID: 0015_retention_audit_events
Revises: 0014_idempotency_created_at
Create Date: 2026-12-09

Adds an immutable ``retention_audit_events`` table that records every
prune sweep (target, rows deleted, cutoff, replica, timestamp) so
compliance can prove what was deleted and when.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0015_retention_audit_events"
down_revision: str | tuple[str, ...] | None = "0014_idempotency_created_at"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "retention_audit_events",
        sa.Column("audit_id", sa.String(36), primary_key=True),
        sa.Column("target", sa.String(64), nullable=False),
        sa.Column("rows_deleted", sa.Integer(), nullable=False),
        sa.Column("cutoff", sa.DateTime(), nullable=False),
        sa.Column("replica_id", sa.String(128), nullable=False),
        sa.Column("timestamp", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_retention_audit_events_target", "retention_audit_events", ["target"])


def downgrade() -> None:
    op.drop_index("ix_retention_audit_events_target", table_name="retention_audit_events")
    op.drop_table("retention_audit_events")