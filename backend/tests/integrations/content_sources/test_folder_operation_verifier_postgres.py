# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""The worker receives success only after the verifier commits the exact workbook receipt."""

import os
from dataclasses import replace
from hashlib import sha256

import psycopg
import pytest
from provider_http_fixture import Entry
from provider_http_fixture import provider_http as provider_http
from pydantic import TypeAdapter
from test_paused_folder_upgrade_postgres import command, public_client, request_json, validated_upgrade
from test_paused_folder_upgrade_postgres import folder_process as folder_process
from test_paused_folder_upgrade_postgres import folder_roles as folder_roles
from test_paused_folder_upgrade_postgres import historical as historical
from test_paused_folder_upgrade_postgres import lifecycle as lifecycle
from test_paused_folder_upgrade_postgres import producer as producer
from test_paused_folder_upgrade_postgres import review as review
from test_paused_folder_upgrade_postgres import socket_dir as socket_dir
from test_paused_folder_upgrade_postgres import source_database as source_database
from test_paused_folder_upgrade_postgres import source_files as source_files
from test_paused_folder_upgrade_postgres import workbook_verifiers as workbook_verifiers
from test_paused_folder_upgrade_postgres import worker as worker

from koinon.integrations.content_sources.folder_policy_upgrades import UpgradeClaim
from koinon.integrations.content_sources.folder_upgrade_worker_socket import OperationVerifierClient


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_worker_verifies_retained_workbook_and_commits_one_lease_receipt(
    producer, folder_process, source_database, provider_http, folder_roles, workbook_verifiers
):
    owner, _, engine = source_database
    provider_http.put(Entry("other-folder", "Other folder", "drive"))
    route = f"mappings/{producer.mapping_id}/upgrade-operations"
    async with folder_process("api") as api, public_client(api) as client:
        selection, paused, validation = await validated_upgrade(client, producer, engine)
        first = await request_json(
            client,
            "POST",
            route,
            202,
            json={**selection, **command(paused["revision"]), "validation_id": validation["validation_id"]},
        )
        op = first["operation_id"]
        login = folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
        with psycopg.connect(
            login.set(drivername="postgresql").render_as_string(hide_password=False), autocommit=True
        ) as publisher:
            page = publisher.execute("SELECT koinon_adoption.enumerate_operation(%s,128)", (op,)).fetchone()[
                0
            ]
            assert page["state"] == "verifying"
            claim = TypeAdapter(UpgradeClaim).validate_python(
                publisher.execute("SELECT koinon_adoption.claim_operation(%s)", (op,)).fetchone()[0]
            )
        transport = OperationVerifierClient(workbook_verifiers[0].path, expected_uid=os.getuid())
        assert await transport.verify(replace(claim, lease=claim.lease + 1)) == "changed"
        # Fail at transaction commit after the SQL function has returned its successful result.
        with psycopg.connect(owner.render_as_string(hide_password=False), autocommit=True) as admin:
            admin.execute("""CREATE FUNCTION public.reject_fixture_receipt() RETURNS trigger
                LANGUAGE plpgsql AS $$ BEGIN
                    RAISE EXCEPTION 'commit conflict' USING ERRCODE='40001';
                END $$""")
            admin.execute("""CREATE CONSTRAINT TRIGGER reject_fixture_receipt
                AFTER INSERT ON koinon_adoption.operation_receipts DEFERRABLE INITIALLY DEFERRED
                FOR EACH ROW EXECUTE FUNCTION public.reject_fixture_receipt()""")
            try:
                assert await transport.verify(claim) == "retryable"
                assert admin.execute(
                    "SELECT count(*) FROM koinon_adoption.operation_receipts WHERE operation_id=%s", (op,)
                ).fetchone() == (0,)
            finally:
                admin.execute("DROP TRIGGER reject_fixture_receipt ON koinon_adoption.operation_receipts")
                admin.execute("DROP FUNCTION public.reject_fixture_receipt()")
        assert await transport.verify(claim) == "verified"
        with psycopg.connect(owner.render_as_string(hide_password=False)) as check:
            receipt = check.execute(
                "SELECT token,remote_sha,remote_size,observed_at<=recorded_at "
                "FROM koinon_adoption.operation_receipts "
                "WHERE operation_id=%s AND object_id=%s",
                (op, claim.object_id),
            ).fetchall()

        assert receipt == [
            (claim.lease, sha256(producer.entry.content).hexdigest(), len(producer.entry.content), True)
        ]
        assert await transport.verify(claim) == "changed"
        status = await request_json(client, "GET", f"{route}/{op}")
        assert (status["state"], status["verified"], status["total"]) == ("ready", 1, 1)
