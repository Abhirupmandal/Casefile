"""A populated schema must survive the migration cycle on Postgres.

0013 adds ``idempotency_ledger.response_data``, relaxes two ``execution_id``
columns to nullable, backfills model defaults into NULL rows and then tightens
ten columns to NOT NULL. On Postgres those ``batch_alter_table`` blocks become
real ``ALTER TABLE`` statements instead of a table recreate, so the failure
modes differ from SQLite:

- the downgrade must restore NOT NULL on ``execution_id`` while marker rows with
  no execution exist, which is why it writes ``''`` first;
- the re-upgrade must re-tighten a table that already holds rows, and the
  backfill UPDATEs must be no-ops rather than overwriting real values.

The test drives upgrade -> downgrade -> upgrade with one row in every table 0013
touches, then reverses the whole chain to ``base`` and upgrades again. ``base``
runs 0001's downgrade, which drops the tables, so no row can outlive that step:
row preservation is asserted across the 0013 -> 0012 boundary, which is where
0013's own downgrade runs on data. The full cycle is asserted to be clean and to
leave a schema with no drift.
"""

from __future__ import annotations

import os
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect

from casefile.models.persistence import Base, get_engine
from tests.integration._pg import postgres_url_or_skip, temporary_schema

REPO_ROOT = Path(__file__).resolve().parents[2]

# Every table revision 0013 alters.
TABLE_NAMES = (
    "claims",
    "damage_estimates",
    "claim_documents",
    "human_approvals",
    "budget_snapshots",
    "checkpoints",
    "idempotency_ledger",
)

# The revision 0013 revises; downgrading to it runs 0013's own downgrade.
PRIOR_REVISION = "0012_decision_explanations"

# Columns whose value the downgrade changes by design, and what must be there
# afterwards. ``response_data`` is dropped by the downgrade and recreated empty;
# the two NULL ``execution_id`` markers become the documented ``''`` placeholder
# because NOT NULL cannot be restored while a NULL remains.
EXPECTED_AFTER_CYCLE: dict[tuple[str, str], object] = {
    ("idempotency_ledger", "response_data"): None,
    ("idempotency_ledger", "execution_id"): "",
    ("checkpoints", "execution_id"): "",
}

# Values chosen so the NULL branches of 0013 actually run on the way down.
OVERRIDES: dict[tuple[str, str], object] = {
    ("idempotency_ledger", "execution_id"): None,
    ("idempotency_ledger", "response_data"): '{"replayed": true}',
    ("checkpoints", "execution_id"): None,
}

_MISSING = object()


def _sample(column: sa.Column[Any], table: str) -> object:
    """A valid value for a NOT NULL column, derived from its type."""
    column_type = column.type
    if isinstance(column_type, sa.JSON):
        return {"probe": table}
    if isinstance(column_type, sa.Boolean):
        return False
    if isinstance(column_type, sa.Numeric):
        return Decimal("42.50")
    if isinstance(column_type, sa.Integer):
        return 7
    if isinstance(column_type, sa.Float):
        return 1.5
    if isinstance(column_type, sa.DateTime):
        return datetime(2026, 1, 2, 3, 4, 5)
    if isinstance(column_type, sa.Date):
        return date(2026, 1, 2)
    if isinstance(column_type, sa.Time):
        return time(3, 4, 5)
    if isinstance(column_type, sa.LargeBinary):
        return b"probe"
    if isinstance(column_type, sa.Text):
        return f"{table}.{column.name}"
    if isinstance(column_type, sa.String):
        value = f"{table}.{column.name}"
        length = column_type.length
        return value[:length] if length else value
    raise AssertionError(f"no sample value for {table}.{column.name} ({column_type})")


def _insert_one_row_per_table(engine: Engine) -> None:
    """Insert a row into every table 0013 alters, from the migrated schema."""
    metadata = sa.MetaData()
    metadata.reflect(bind=engine, only=list(TABLE_NAMES))
    with engine.begin() as connection:
        for table_name in TABLE_NAMES:
            table = metadata.tables[table_name]
            values: dict[str, object] = {}
            for column in table.columns:
                override = OVERRIDES.get((table_name, column.name), _MISSING)
                if override is not _MISSING:
                    values[column.name] = override
                elif column.nullable and not column.primary_key:
                    # Optional columns stay NULL: less to explain if a value moves.
                    values[column.name] = None
                else:
                    values[column.name] = _sample(column, table_name)
            connection.execute(table.insert().values(**values))


def _read_rows(engine: Engine, tables: tuple[str, ...] = TABLE_NAMES) -> dict[str, dict[str, Any]]:
    """The single row of each table, keyed by column name."""
    metadata = sa.MetaData()
    metadata.reflect(bind=engine, only=list(tables))
    rows: dict[str, dict[str, Any]] = {}
    with engine.connect() as connection:
        for table_name in tables:
            table = metadata.tables[table_name]
            rows[table_name] = dict(connection.execute(sa.select(table)).mappings().one())
    return rows


def _assert_rows_preserved(
    before: dict[str, dict[str, Any]],
    after: dict[str, dict[str, Any]],
    *,
    drop_recreated: bool,
) -> None:
    """Every column value must be unchanged, except the documented three."""
    for table_name, before_row in before.items():
        after_row = after[table_name]
        for column_name, value in before_row.items():
            expected = EXPECTED_AFTER_CYCLE.get((table_name, column_name), value)
            if (table_name, column_name) == ("idempotency_ledger", "response_data"):
                continue  # handled below: the column does not exist while down
            assert after_row[column_name] == expected, (table_name, column_name)
    if drop_recreated:
        assert "response_data" not in after["idempotency_ledger"]
    else:
        assert (
            after["idempotency_ledger"]["response_data"]
            == EXPECTED_AFTER_CYCLE[("idempotency_ledger", "response_data")]
        )


@pytest.mark.integration
def test_populated_schema_survives_the_full_cycle() -> None:
    with temporary_schema(postgres_url_or_skip()) as scoped:
        cfg = Config(str(REPO_ROOT / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", scoped)
        engine = get_engine(scoped)
        try:
            with mock.patch.dict(os.environ, {"CASEFILE_DATABASE_URL": scoped}):
                command.upgrade(cfg, "head")
                _insert_one_row_per_table(engine)
                at_head = _read_rows(engine)

                # 0013 and 0014 reverse while every table they touch holds a row.
                command.downgrade(cfg, PRIOR_REVISION)
                after_downgrade = _read_rows(engine)
                _assert_rows_preserved(at_head, after_downgrade, drop_recreated=True)
                assert "ix_idempotency_ledger_created_at" not in {
                    index["name"] for index in inspect(engine).get_indexes("idempotency_ledger")
                }

                # Re-upgrade: the backfill must not overwrite real values, and the
                # NOT NULL tightening must succeed on a table that already has rows.
                command.upgrade(cfg, "head")
                after_upgrade = _read_rows(engine)
                _assert_rows_preserved(at_head, after_upgrade, drop_recreated=False)
                assert "ix_idempotency_ledger_created_at" in {
                    index["name"] for index in inspect(engine).get_indexes("idempotency_ledger")
                }

                # The whole chain reverses: 0001's downgrade drops the tables, so
                # this proves the reversal is clean, not that rows survive it.
                command.downgrade(cfg, "base")
                remaining = set(inspect(engine).get_table_names())
                assert not (set(TABLE_NAMES) & remaining), remaining

                command.upgrade(cfg, "head")
                restored = set(inspect(engine).get_table_names())
                for table_name in TABLE_NAMES:
                    assert table_name in restored, table_name
                with engine.connect() as connection:
                    diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
                assert diff == [], f"drift after a full cycle on postgres: {diff}"
        finally:
            engine.dispose()
