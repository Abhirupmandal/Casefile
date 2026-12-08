"""Phase 15: index the idempotency ledger's retention key.

Revision ID: 0014_idempotency_created_at
Revises: 0013_idempotency_response_data
Create Date: 2026-12-08

The retention sweep deletes claims older than ``IdempotencyStore.TTL_HOURS``
selector ``created_at < cutoff``; without an index that is a full table scan of
the fastest-growing table in the database. Additive only: the index is created
empty and no row is touched, so it is safe on a live database.

SQLite and PostgreSQL both keep the index in sync with existing rows on
``CREATE INDEX``, so the sweep can run immediately after the upgrade.
"""

from __future__ import annotations

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0014_idempotency_created_at"
down_revision: str | tuple[str, ...] | None = "0013_idempotency_response_data"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_INDEX_NAME = "ix_idempotency_ledger_created_at"


def upgrade() -> None:
    op.create_index(_INDEX_NAME, "idempotency_ledger", ["created_at"])


def downgrade() -> None:
    op.drop_index(_INDEX_NAME, table_name="idempotency_ledger")
