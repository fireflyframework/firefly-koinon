# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise the shared nested-folder SQL path on an explicitly owned PostgreSQL fixture."""

import os

import psycopg
import pytest
from sqlalchemy.engine import make_url
from test_query_service import (
    test_nested_dataset_history_uses_complete_active_ancestry_before_count as nested_history,
)

from tests.private_postgres_socket import owned_bulk_database

pytestmark = pytest.mark.integration


@pytest.fixture
def query_url():
    with owned_bulk_database("nested_query_") as url:
        yield url.render_as_string(hide_password=False)


async def test_nested_dataset_history_postgres(queries):
    await nested_history(queries)


@pytest.fixture
def verify_database_removed():
    if not os.getenv("KOINON_TEST_BULK_POSTGRES_URL"):
        pytest.skip("Requires an explicitly owned PostgreSQL test service")
    database = []
    yield database
    if not database:
        return
    maintenance = make_url(os.environ["KOINON_TEST_BULK_POSTGRES_URL"]).set(drivername="postgresql")
    with psycopg.connect(maintenance.render_as_string(hide_password=False)) as connection:
        assert (
            connection.execute("SELECT 1 FROM pg_database WHERE datname=%s", (database[0],)).fetchone()
            is None
        )


def test_nested_query_database_is_removed_after_use(verify_database_removed, query_url):
    target = make_url(query_url).set(drivername="postgresql")
    verify_database_removed.append(target.database)
    with psycopg.connect(target.render_as_string(hide_password=False)) as connection:
        assert connection.execute("SELECT current_database()").fetchone() == (target.database,)
