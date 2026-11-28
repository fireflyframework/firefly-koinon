# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise the worker's leased verification transport with real Unix peers."""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from test_folder_activation_journey_postgres import folder_process as folder_process
from test_folder_activation_journey_postgres import folder_roles as folder_roles
from test_folder_activation_journey_postgres import lifecycle as lifecycle
from test_folder_activation_journey_postgres import provider_http as provider_http
from test_folder_activation_journey_postgres import review as review
from test_operation_privileges_postgres import provisioned_source_processes as provisioned_source_processes
from test_provider_observation import socket_dir as socket_dir
from test_source_migration_postgres import source_database as source_database

from koinon.integrations.content_sources.folder_policy_upgrades import UpgradeClaim
from koinon.integrations.content_sources.folder_upgrade_worker_socket import (
    OperationVerifierClient,
    WorkerVerificationSocket,
)


@pytest.mark.asyncio
async def test_worker_sends_only_the_leased_identity(socket_dir):
    claim = UpgradeClaim(uuid4(), "sheet", 7, datetime.now(UTC) + timedelta(minutes=2))
    seen = []

    async def verify(work):
        seen.append((work.operation_id, work.object_id, work.lease))
        return "denied"

    endpoint = WorkerVerificationSocket(None, peer_uid=os.geteuid(), verify_operation=verify)
    path = str(socket_dir / "worker.sock")
    async with await asyncio.start_unix_server(endpoint.handle, path, limit=1024):
        client = OperationVerifierClient(path, expected_uid=os.geteuid())
        assert await client.verify(claim) == "denied"
        assert seen == [(str(claim.operation_id), claim.object_id, 7)]
        untrusted = OperationVerifierClient(path, expected_uid=os.geteuid() + 1)
        assert await untrusted.verify(claim) == "unavailable"
        assert len(seen) == 1


def seed_manifest(admin, operation):
    admin.execute("INSERT INTO koinon_adoption.operation_epochs VALUES('tenant','mapping',1)")
    admin.execute(
        """INSERT INTO koinon_adoption.operations
        (id,tenant_id,owner_id,mapping_id,client_key,session_hash,validation_id,initial_validation,
         validated_request,authority_sha256,manifest_sha256,baseline,request,population_epoch,
         scan_bound,state,expires_at,inspected,total,sealed)
        VALUES(%s,'tenant','owner','mapping',%s,'browser',%s,%s,'request','auth','manifest',
            '{}','{}',1,20,'verifying',now()+interval '1 hour',1,1,true)""",
        (operation, uuid4(), uuid4(), uuid4()),
    )
    admin.execute(
        "INSERT INTO koinon_adoption.operation_items(operation_id,object_id) VALUES(%s,'sheet')",
        (operation,),
    )


@pytest.mark.integration
async def test_restarted_scheduler_recovers_a_claim_under_the_worker_login(provisioned_source_processes):
    from sqlalchemy.ext.asyncio import create_async_engine

    from koinon.integrations.content_sources.folder_upgrade_worker import (
        FolderUpgradeScheduler,
        SqlUpgradeWork,
    )

    owner, roles = provisioned_source_processes
    login = roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
    operation = uuid4()
    first = create_async_engine(login.set(drivername="postgresql+asyncpg"))
    second = create_async_engine(login.set(drivername="postgresql+asyncpg"))
    with psycopg.connect(owner.render_as_string(hide_password=False), autocommit=True) as admin:
        seed_manifest(admin, operation)
        try:
            initial = SqlUpgradeWork(first.begin, login.username)
            assert await initial.next_operation() == operation
            abandoned = await initial.claim_item(operation)
            assert abandoned.object_id == "sheet"
            await first.dispose()
            admin.execute(
                "UPDATE koinon_adoption.operation_slots SET expires_at=now() WHERE operation_id=%s",
                (operation,),
            )
            admin.execute(
                "UPDATE koinon_adoption.operation_items SET available_at=now() WHERE operation_id=%s",
                (operation,),
            )
            recovered = SqlUpgradeWork(second.begin, login.username)

            class Verifier:
                async def verify(self, claim):
                    assert claim.lease > abandoned.lease
                    await recovered.fail(abandoned, "changed")
                    return "denied"

            await FolderUpgradeScheduler(recovered, Verifier()).tick()
            assert admin.execute(
                "SELECT state,issue,failed_id FROM koinon_adoption.operations WHERE id=%s", (operation,)
            ).fetchone() == ("access_required", "denied", "sheet")
            assert await recovered.next_operation() is None
        finally:
            await first.dispose()
            await second.dispose()


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_only_the_activated_worker_schedules_upgrade_operations(folder_process, source_database):
    from koinon.integrations.content_sources.folder_upgrade_worker import FolderUpgradeScheduler

    owner = source_database[0].render_as_string(hide_password=False)
    operation = uuid4()
    with psycopg.connect(owner, autocommit=True) as admin:
        seed_manifest(admin, operation)
        admin.execute("""
            CREATE FUNCTION notify_upgrade_claim() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN PERFORM pg_notify('folder_upgrade_claimed',NEW.operation_id::text); RETURN NEW; END $$
        """)
        admin.execute("""
            CREATE TRIGGER notify_upgrade_claim AFTER UPDATE ON koinon_adoption.operation_items
            FOR EACH ROW WHEN (NEW.attempts > OLD.attempts) EXECUTE FUNCTION notify_upgrade_claim()
        """)
        admin.execute("LISTEN folder_upgrade_claimed")
        async with folder_process("worker"):
            observed = await asyncio.to_thread(lambda: next(admin.notifies(timeout=15, stop_after=1), None))
            assert observed is not None and observed.payload == str(operation)
    async with folder_process("api") as api:
        assert not api.container.contains_type(FolderUpgradeScheduler)
