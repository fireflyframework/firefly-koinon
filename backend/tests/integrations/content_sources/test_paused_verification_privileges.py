# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Verifier startup must detect grants that allow editing its own attestations."""

import psycopg
import pytest
from psycopg import sql
from pyfly.kernel import ConflictException
from test_operation_privileges_postgres import provisioned_source_processes as provisioned_source_processes
from test_source_migration_postgres import source_database as source_database

from koinon.integrations.content_sources.adoption_postgres import FolderVerifierRecords
from koinon.integrations.content_sources.paused_verification_records import PausedVerificationRecords

pytestmark = pytest.mark.integration


async def test_verifier_refuses_direct_grant_on_the_paused_proof(provisioned_source_processes):
    owner, folder_roles = provisioned_source_processes
    primary = folder_roles["KOINON_FOLDER_VERIFIER_DATABASE_URL"]
    canon = folder_roles["KOINON_FOLDER_VERIFIER_CANON_DATABASE_URL"]
    records = FolderVerifierRecords(primary, primary.username, canon, canon.username)
    role = sql.Identifier(primary.username)
    try:
        paused = PausedVerificationRecords(records)
        await paused.ready()
        with psycopg.connect(owner.render_as_string(hide_password=False), autocommit=True) as admin:
            admin.execute(sql.SQL("GRANT UPDATE(stamp) ON koinon_adoption.paused_items TO {}").format(role))
            with pytest.raises(ConflictException):
                await paused.ready()
            admin.execute(
                sql.SQL("REVOKE UPDATE(stamp) ON koinon_adoption.paused_items FROM {}").format(role)
            )
        await paused.ready()
    finally:
        await records.close()
