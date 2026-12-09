"""Postgres parity for the migrations-vs-models drift check.

``tests/unit/test_persistence.py::test_migrated_schema_matches_models`` compares
a freshly migrated SQLite schema with ``Base.metadata``. SQLite is not the only
schema the migrations have to produce: Postgres reflects column types, defaults,
indexes and constraints differently, and the batch-recreated tables from 0013 go
through native ``ALTER TABLE`` there. A revision that agrees with the models on
SQLite but not on Postgres would otherwise reach production unnoticed.

This runs the same ``compare_metadata`` comparison against the Postgres the CI
integration job provisions, in its own throwaway schema so it cannot collide
with (or drop) tables the rest of the suite created. Skips when
``CASEFILE_DATABASE_URL`` is not a Postgres URL, which is every local run that
has no server.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

from casefile.models.persistence import Base
from tests.integration._pg import postgres_url_or_skip, temporary_schema

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.integration
class TestPostgresMigrationDrift:
    def test_migrated_schema_matches_models(self) -> None:
        """``alembic upgrade head`` on Postgres must equal the ORM models."""
        with temporary_schema(postgres_url_or_skip()) as scoped:
            cfg = Config(str(REPO_ROOT / "alembic.ini"))
            cfg.set_main_option("sqlalchemy.url", scoped)
            # migrations/env.py prefers the env var over the Alembic config URL.
            with mock.patch.dict(os.environ, {"CASEFILE_DATABASE_URL": scoped}):
                command.upgrade(cfg, "head")

            engine = create_engine(scoped)
            try:
                with engine.connect() as connection:
                    context = MigrationContext.configure(connection)
                    diff = compare_metadata(context, Base.metadata)
                    migrated_tables = set(connection.dialect.get_table_names(connection))
            finally:
                engine.dispose()

            # An empty diff is also what an un-migrated schema would produce if the
            # upgrade silently wrote somewhere else, so prove the tables are here.
            assert "idempotency_ledger" in migrated_tables
            assert "claims" in migrated_tables
            assert diff == [], f"migrations drifted from models on postgres: {diff}"
