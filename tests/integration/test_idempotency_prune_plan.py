"""The retention sweep must stay an index scan on ``created_at``.

Prune deletes ``created_at < cutoff``. Without the 0014 index that is a full scan
of the fastest-growing table, run on a schedule by every replica. A future edit
that wraps the column in a function or casts it would keep every other test green
while turning the sweep into a scan, so this asks Postgres for the plan of the
statement the ledger actually executes.

Plans depend on statistics, so the test loads a realistic number of rows and asks
the planner to avoid a sequential scan. That makes the question deterministic:
*can* this predicate use the index? A query that cannot use it still reports a
``Seq Scan``, which is what fails the test.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from casefile.checkpoint.ledger import prune_statement
from casefile.models.persistence import IdempotencyRecord, get_engine, init_db
from tests.integration._pg import postgres_url_or_skip, temporary_schema

INDEX_NAME = "ix_idempotency_ledger_created_at"
ROW_COUNT = 5_000
EXPIRED_ROWS = 25  # a small tail, so the index is the cheaper plan


@pytest.mark.integration
def test_sweep_uses_the_created_at_index() -> None:
    with temporary_schema(postgres_url_or_skip()) as scoped:
        engine = get_engine(scoped)
        try:
            init_db(engine)
            # Naive timestamp: these columns are TIMESTAMP WITHOUT TIME ZONE.
            now = datetime.now(UTC).replace(tzinfo=None)
            rows = [
                {
                    "idempotency_key": f"key-{index:06d}",
                    "workflow_run_id": "run-1",
                    "execution_id": None,
                    "sequence_no": 0,
                    "result_kind": "idempotency",
                    "result_ref": "hash",
                    "response_data": "{}",
                    "created_at": now - timedelta(days=10) if index < EXPIRED_ROWS else now,
                }
                for index in range(ROW_COUNT)
            ]
            ledger_table = IdempotencyRecord.metadata.tables["idempotency_ledger"]
            with engine.begin() as connection:
                connection.execute(ledger_table.insert(), rows)
                connection.execute(text("ANALYZE idempotency_ledger"))

            cutoff = now - timedelta(hours=72)
            statement = str(
                prune_statement(cutoff).compile(
                    dialect=engine.dialect, compile_kwargs={"literal_binds": True}
                )
            )
            with engine.connect() as connection:
                connection.execute(text("SET enable_seqscan = off"))
                plan = list(connection.execute(text(f"EXPLAIN {statement}")).scalars().all())
        finally:
            engine.dispose()

        rendered = "\n".join(plan)
        assert any(INDEX_NAME in line for line in plan), rendered
        assert not any("Seq Scan on idempotency_ledger" in line for line in plan), rendered
