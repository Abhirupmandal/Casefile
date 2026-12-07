"""Phase 15: idempotent response replay + migrated-schema/model parity.

Revision ID: 0013_idempotency_response_data
Revises: 0012_decision_explanations
Create Date: 2026-12-07

Adds ``idempotency_ledger.response_data`` so a replay of a repeated request
returns the body recorded by the original execution, and relaxes
``execution_id`` to nullable on the ledger and checkpoint tables (a claim may
be recorded outside an agent execution).

The rest of the revision closes drift between the migrated schema and the
SQLAlchemy models: columns added by earlier *additive* revisions were created
nullable, while the models declare them NOT NULL with a Python-side default.
SQLite has no ALTER COLUMN, so Alembic batch mode recreates the affected
tables; NULL rows are backfilled with the model default first so the recreate
cannot fail on existing data. ``tests/unit/test_persistence.py`` asserts the
migrated schema matches the models, so future drift fails CI.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0013_idempotency_response_data"
down_revision: str | tuple[str, ...] | None = "0012_decision_explanations"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    # --- Idempotent replay body -------------------------------------------
    op.add_column("idempotency_ledger", sa.Column("response_data", sa.Text(), nullable=True))
    with op.batch_alter_table("idempotency_ledger") as batch_op:
        batch_op.alter_column("execution_id", existing_type=sa.String(36), nullable=True)

    # --- Checkpoint parity -------------------------------------------------
    with op.batch_alter_table("checkpoints") as batch_op:
        batch_op.alter_column("execution_id", existing_type=sa.String(36), nullable=True)

    # --- Backfill model defaults into NULL rows ----------------------------
    op.execute("UPDATE claims SET reported_date = '' WHERE reported_date IS NULL")
    op.execute("UPDATE claims SET priority = 'NORMAL' WHERE priority IS NULL")
    op.execute("UPDATE claims SET submitted_by = 'system' WHERE submitted_by IS NULL")
    op.execute("UPDATE claims SET submitted_at = created_at WHERE submitted_at IS NULL")
    op.execute("UPDATE damage_estimates SET estimate_id = estimate_ref WHERE estimate_id IS NULL")
    op.execute(
        "UPDATE claim_documents SET extraction_status = 'PENDING' "
        "WHERE extraction_status IS NULL"
    )
    op.execute("UPDATE human_approvals SET request_version = 1 WHERE request_version IS NULL")
    op.execute("UPDATE budget_snapshots SET agent_steps = 0 WHERE agent_steps IS NULL")
    op.execute("UPDATE budget_snapshots SET agent_retries = 0 WHERE agent_retries IS NULL")
    op.execute("UPDATE budget_snapshots SET elapsed_seconds = 0 WHERE elapsed_seconds IS NULL")

    # --- Tighten to the NOT NULL columns the models declare ----------------
    with op.batch_alter_table("claims") as batch_op:
        batch_op.alter_column("reported_date", existing_type=sa.String(10), nullable=False)
        batch_op.alter_column("priority", existing_type=sa.String(16), nullable=False)
        batch_op.alter_column("submitted_by", existing_type=sa.String(128), nullable=False)
        batch_op.alter_column("submitted_at", existing_type=sa.DateTime(), nullable=False)
    with op.batch_alter_table("damage_estimates") as batch_op:
        batch_op.alter_column("estimate_id", existing_type=sa.String(36), nullable=False)
    with op.batch_alter_table("claim_documents") as batch_op:
        batch_op.alter_column("extraction_status", existing_type=sa.String(16), nullable=False)
    with op.batch_alter_table("human_approvals") as batch_op:
        batch_op.alter_column("request_version", existing_type=sa.Integer(), nullable=False)
    with op.batch_alter_table("budget_snapshots") as batch_op:
        batch_op.alter_column("agent_steps", existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column("agent_retries", existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column("elapsed_seconds", existing_type=sa.Integer(), nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("budget_snapshots") as batch_op:
        batch_op.alter_column("agent_steps", existing_type=sa.Integer(), nullable=True)
        batch_op.alter_column("agent_retries", existing_type=sa.Integer(), nullable=True)
        batch_op.alter_column("elapsed_seconds", existing_type=sa.Integer(), nullable=True)
    with op.batch_alter_table("human_approvals") as batch_op:
        batch_op.alter_column("request_version", existing_type=sa.Integer(), nullable=True)
    with op.batch_alter_table("claim_documents") as batch_op:
        batch_op.alter_column("extraction_status", existing_type=sa.String(16), nullable=True)
    with op.batch_alter_table("damage_estimates") as batch_op:
        batch_op.alter_column("estimate_id", existing_type=sa.String(36), nullable=True)
    with op.batch_alter_table("claims") as batch_op:
        batch_op.alter_column("submitted_at", existing_type=sa.DateTime(), nullable=True)
        batch_op.alter_column("submitted_by", existing_type=sa.String(128), nullable=True)
        batch_op.alter_column("priority", existing_type=sa.String(16), nullable=True)
        batch_op.alter_column("reported_date", existing_type=sa.String(10), nullable=True)

    # NOT NULL cannot be restored while NULL rows exist; claimed-without-execution
    # rows are marker rows, so an empty placeholder keeps the downgrade lossless
    # for every row that already had an execution id.
    op.execute("UPDATE checkpoints SET execution_id = '' WHERE execution_id IS NULL")
    with op.batch_alter_table("checkpoints") as batch_op:
        batch_op.alter_column("execution_id", existing_type=sa.String(36), nullable=False)

    op.execute("UPDATE idempotency_ledger SET execution_id = '' WHERE execution_id IS NULL")
    with op.batch_alter_table("idempotency_ledger") as batch_op:
        batch_op.alter_column("execution_id", existing_type=sa.String(36), nullable=False)
    op.drop_column("idempotency_ledger", "response_data")
