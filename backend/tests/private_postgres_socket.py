# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Create and remove per-test databases on an explicitly owned local PostgreSQL service."""

import os
import stat
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import make_url


@contextmanager
def owned_bulk_database(prefix, *, require_socket=False):
    uri = os.getenv("KOINON_TEST_BULK_POSTGRES_URL")
    if not uri:
        pytest.skip("Requires an explicitly owned PostgreSQL test service")
    url = make_url(uri)
    directory = Path(url.query.get("host", ""))
    if url.host == "127.0.0.1" and not require_socket:
        assert url.port != 18783 and not url.query
    else:
        assert url.host is None and url.port is None
        assert set(url.query) == {"host", "port"} and str(url.query["port"]).isdigit()
        assert directory.parent == Path("/tmp") and directory.name.startswith("koinon-bulk-pg-")
        info = directory.lstat()
        assert stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and info.st_mode & 0o077 == 0

    name = prefix + uuid4().hex
    identifier = sql.Identifier(name)
    maintenance = url.set(drivername="postgresql").render_as_string(hide_password=False)

    with psycopg.connect(maintenance, autocommit=True) as connection:
        connection.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(identifier)
        )
        try:
            yield url.set(drivername="postgresql+asyncpg", database=name)
        finally:
            connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(identifier))


def owned_bulk_role(request, uri, prefix):
    name = prefix + uuid4().hex[:12]
    identifier = sql.Identifier(name)

    def drop_role():
        with psycopg.connect(uri, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP OWNED BY {}").format(identifier))
            connection.execute(sql.SQL("DROP ROLE {}").format(identifier))

    with psycopg.connect(uri, autocommit=True) as connection:
        connection.execute(
            sql.SQL(
                "CREATE ROLE {} NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOREPLICATION NOBYPASSRLS"
            ).format(identifier)
        )
        request.addfinalizer(drop_role)
    return name
