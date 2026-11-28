# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""The actual bulk origin guard uses a fresh primary PostgreSQL policy snapshot."""

import pytest
import test_bulk_ingestion_authority as cases
from test_bulk_ingestion_authority import captured as captured
from test_bulk_ingestion_authority import client as client
from test_bulk_ingestion_authority import knowledge_core as knowledge_core

from tests.private_postgres_socket import owned_bulk_database

test_bulk_origin = cases.test_bulk_origin_reaches_real_ingestion_capture_without_borrowing_ambient_identity
test_bulk_revocation = cases.test_bulk_reconstructed_origin_still_denies_current_revocation
test_bulk_queue_recheck = cases.test_queue_recheck_preserves_origin_for_actual_native_policy

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def owned_postgres_primary(monkeypatch):
    with owned_bulk_database("bulk_origin_") as url:
        primary = url.render_as_string(hide_password=False)
        import koinon.app

        original = koinon.app.create_application

        def configured(values):
            values["koinon"]["knowledge"]["enabled"] = True
            values["pyfly"]["data"]["relational"]["url"] = primary
            return original(values)

        monkeypatch.setattr(koinon.app, "create_application", configured)
        yield
