"""Postgres parity for the migrations-vs-models drift check.

``tests/unit/test_persistence.py::test_migrated_schema_matches_models`` compares
a freshly migrated SQLite schema with ``Base.metadata``. SQLite is not the only
schema the migrations have to produce: Postgres reflects column types, defaults,
indexes and constraints differently, and the batch-recreated tables from 0013 go
through native ``ALTER TABLE`` there. A revision that agrees with the models on
SQLite but not on Postgres would otherwise reach production unnoticed.

This runs the same ``compare_metadata`` comparison against the Postgres the CI
integration job provisions. Each run gets its own throwaway schema so the check
cannot collide with (or drop) tables the rest of the suite created. Skips when
``CASEFILE_DATABASE_URL`` is not a Postgres URL, which is every local run that
has no server.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest import mock
from uuid import uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from casefile.models.persistence import Base

REPO_ROOT = Path(__file__).resolve().parents[2]


def _postgres_url() -> str:
    """The configured Postgres URL, or skip: this check needs a real server."""
    url = os.environ.get("CASEFILE_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("postgres drift check needs a postgresql CASEFILE_DATABASE_URL")
    return url


def _schema_scoped_url(url: str, schema: str) -> str:
    """``url`` with every statement confined to ``schema`` via ``search_path``.

    A search_path (rather than a second database) keeps the check usable with
    the CI service's single ``casefile`` database and its restricted user.

    The query is assembled by hand: URL-encoding the value would write
    ``%3D`` into ``alembic.ini`` through ``set_main_option``, and configparser
    reads a bare ``%`` as an interpolation error. libpq takes
    ``-csearch_path=<name>`` unencoded, so nothing needs escaping.
    """
    base = make_url(url)
    bare = base.set(query=None).render_as_string(hide_password=False)
    params = [f"{key}={value}" for key, value in base.query.items()]
    params.append(f"options=-csearch_path={schema}")
    return f"{bare}?{'&'.join(params)}"


@pytest.mark.integration
class TestPostgresMigrationDrift:
    def test_migrated_schema_matches_models(self) -> None:
        """``alembic upgrade head`` on Postgres must equal the ORM models."""
        url = _postgres_url()
        schema = f"drift_{uuid4().hex[:12]}"

        admin = create_engine(url)
        try:
            with admin.begin() as connection:
                connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        finally:
            admin.dispose()

        scoped = _schema_scoped_url(url, schema)
        try:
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
        finally:
            admin = create_engine(url)
            try:
                with admin.begin() as connection:
                    connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            finally:
                admin.dispose()

        # An empty diff is also what an un-migrated schema would produce if the
        # upgrade silently wrote somewhere else, so prove the tables are here.
        assert "idempotency_ledger" in migrated_tables
        assert "claims" in migrated_tables
        assert diff == [], f"migrations drifted from models on postgres: {diff}"
