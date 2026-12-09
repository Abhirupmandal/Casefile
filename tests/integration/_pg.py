"""Helpers for integration tests that need a live Postgres server.

The CI integration job provisions one. A local run without one skips these
tests rather than failing, so the suite stays green on a laptop with no server.

Each test gets its own throwaway schema inside the configured database: that
keeps the tests independent of each other and of whatever else wrote to the
database, without needing a second database or a superuser to create one.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


def postgres_url_or_skip() -> str:
    """The configured Postgres URL, or skip: these tests need a real server."""
    url = os.environ.get("CASEFILE_DATABASE_URL", "")
    if not url.startswith("postgresql"):
        pytest.skip("needs a postgresql CASEFILE_DATABASE_URL")
    return url


def schema_scoped_url(url: str, schema: str) -> str:
    """``url`` with every statement confined to ``schema`` via ``search_path``.

    Assembled by hand. URL-encoding the value writes ``%3D`` into
    ``alembic.ini`` through ``set_main_option``, and configparser reads a bare
    ``%`` as an interpolation error; libpq takes ``-csearch_path=<name>``
    unencoded.
    """
    base = make_url(url)
    bare = base.set(query=None).render_as_string(hide_password=False)
    params = [f"{key}={value}" for key, value in base.query.items()]
    params.append(f"options=-csearch_path={schema}")
    return f"{bare}?{'&'.join(params)}"


@contextmanager
def temporary_schema(url: str) -> Iterator[str]:
    """Yield a scoped URL for a fresh schema, and drop the schema afterwards."""
    schema = f"cf_test_{uuid4().hex[:12]}"
    admin = create_engine(url)
    try:
        with admin.begin() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    finally:
        admin.dispose()
    try:
        yield schema_scoped_url(url, schema)
    finally:
        admin = create_engine(url)
        try:
            with admin.begin() as connection:
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        finally:
            admin.dispose()
