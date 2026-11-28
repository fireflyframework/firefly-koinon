# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Read a previously published PDF through its authenticated original-download route."""

from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

import pymupdf
import pytest
from aiohttp import web
from flycanon.data import TenantGucCustomizer
from provider_http_fixture import PDF, Entry, Provider
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from test_folder_activation_journey_postgres import activation_request
from test_folder_sync_execution_postgres import claim_native, document_pipeline
from test_paused_folder_upgrade_postgres import (
    CALLER,
    command,
    public_client,
    request_json,
    run_folder,
    set_verifier,
)
from test_paused_folder_upgrade_postgres import folder_process as folder_process
from test_paused_folder_upgrade_postgres import folder_roles as folder_roles
from test_paused_folder_upgrade_postgres import lifecycle as lifecycle
from test_paused_folder_upgrade_postgres import provider_http as provider_http
from test_paused_folder_upgrade_postgres import review as review
from test_paused_folder_upgrade_postgres import socket_dir as socket_dir
from test_paused_folder_upgrade_postgres import source_database as source_database
from test_paused_folder_upgrade_postgres import source_files as source_files
from test_paused_folder_upgrade_postgres import workbook_verifiers as workbook_verifiers
from test_paused_folder_upgrade_postgres import worker as worker

from koinon.integrations.content_sources.acknowledgement import PostgresAcknowledgements
from koinon.integrations.content_sources.configuration import PostgresPublicationLocations
from koinon.integrations.content_sources.mapping_policies import SourcePolicies
from koinon.integrations.content_sources.mapping_service import SourceMappings
from koinon.integrations.content_sources.source_publication import SourcePublicationWriter
from koinon.integrations.content_sources.sync_dtos import (
    SourceControlInput,
    SourcePolicyApplyInput,
    SourcePolicyReviewInput,
)
from koinon.integrations.content_sources.sync_intake import SourceSyncIntake
from koinon.knowledge.bulk.authority import BulkAuthority


@pytest.fixture(autouse=True)
def denied_drive_items(monkeypatch):
    denied = set()
    respond = Provider.respond

    async def check_access(provider, request):
        item = request.path.removeprefix("/drive/v3/files/")
        if request.method == "GET" and item in denied:
            provider.requests.append((request.method, request.path, dict(request.query)))
            return web.json_response(
                {"error": {"code": 403, "errors": [{"reason": "insufficientFilePermissions"}]}}, status=403
            )
        return await respond(provider, request)

    monkeypatch.setattr(Provider, "respond", check_access)
    return denied


@pytest.fixture
async def producer(folder_process, review, provider_http):
    from flycanon.config import CanonSettings
    from flycanon.core.configuration import CanonCoreConfiguration
    from flyquery.config import FlyquerySettings
    from flyquery.core.configuration import FlyqueryConfiguration
    from pyfly.core import Config
    from pyfly.data.relational.datasource_registry import DataSourceRegistry

    bean = review.context.get_bean
    native_config = Config({"koinon": {"knowledge": {"ingestion": {}}}})
    registry = bean(DataSourceRegistry)
    for kind, name, factory in (
        (CanonSettings, "canon.settings", CanonCoreConfiguration()),
        (FlyquerySettings, "structured.settings", FlyqueryConfiguration()),
    ):
        review.context.container.register_instance(
            kind, factory.settings(None, registry, native_config), name=name
        )
    policies, mappings = bean(SourcePolicies), bean(SourceMappings)
    selected = review.request.model_copy(
        update={
            "mode": "document",
            "formats": [".pdf"],
            "removal_policy": "pause_for_review",
            "hierarchy": "flatten",
        }
    )
    first = await policies.review(
        *CALLER, "browser-a", SourcePolicyReviewInput(**selected.model_dump(), operation_id=str(uuid4()))
    )
    await policies.apply(
        *CALLER,
        "browser-a",
        first.mapping_id,
        SourcePolicyApplyInput(
            operation_id=str(uuid4()),
            expected_revision=1,
            review_id=first.policy_id,
            review_digest=first.review_digest,
        ),
    )
    run = await mappings.execute(*CALLER, first.mapping_id, "sync", SourceControlInput(**command(1)))
    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), "Quarterly reserve review")
        entry = Entry("file", "Reserve.pdf", "selected", PDF, document.tobytes())
    provider_http.put(entry)
    guard = bean(SourceSyncIntake)
    return SimpleNamespace(
        review=review,
        mixed=True,
        selected=selected,
        mapping_id=first.mapping_id,
        run_id=run.run_id,
        entry=entry,
        contents={entry.id: entry.content},
        guard=guard,
        admission=SimpleNamespace(
            destination=(
                selected.destination.workspace_id,
                selected.destination.project_id,
                selected.destination.parent_id,
            )
        ),
        writer=SourcePublicationWriter(
            guard,
            bean(BulkAuthority),
            SimpleNamespace(get=lambda: mappings),
            locations=PostgresPublicationLocations(),
            acknowledgements=PostgresAcknowledgements(),
        ),
    )


async def upgrade(client, producer):
    mapping = f"mappings/{producer.mapping_id}"
    active = await request_json(client, "GET", mapping)
    assert (active["schema_version"], active["status"]) == (1, "active")
    capabilities = (await request_json(client, "GET", "capabilities"))["folder_processing"]
    routing = capabilities["routing_revision"]
    selected = {
        **producer.selected.model_dump(mode="json", exclude={"mode", "formats", "schema_version"}),
        "schema_version": 2,
        "source_kind": "folder",
        "processing_policy": {
            "kind": "by_file_type",
            "routing_revision": routing,
            "included_formats": [".pdf"],
        },
    }

    await request_json(client, "POST", f"{mapping}/pause", json=command(active["control_revision"]))
    paused = await request_json(client, "GET", mapping)
    assert (paused["schema_version"], paused["status"]) == (1, "paused")
    validation = await request_json(
        client,
        "POST",
        "mapping-validations",
        201,
        json={
            **selected,
            **command(paused["revision"]),
            "mapping_id": producer.mapping_id,
        },
    )
    path = f"mapping-validations/{validation['validation_id']}"
    for _ in range(10):
        if validation["state"] == "complete":
            break
        validation = await request_json(
            client,
            "POST",
            f"{path}/continue",
            json={
                "expected_revision": validation["revision"],
                "continuation_token": validation["continuation_token"],
            },
        )
    assert validation["state"] == "complete"
    preview = await request_json(client, "GET", f"{path}/items")
    assert [(row["name"], row["resolved_mode"]) for row in preview["items"]] == [("Reserve.pdf", "document")]
    receipt = await request_json(
        client,
        "POST",
        f"{mapping}/reviews",
        201,
        json={**selected, **command(paused["revision"]), "validation_id": validation["validation_id"]},
    )
    reviewed = await request_json(client, "GET", f"mapping-reviews/{receipt['policy_id']}/items")
    assert reviewed["can_apply"]
    assert reviewed["normalized_policy"]["destination"] == selected["destination"]
    applied = await request_json(client, "POST", f"{mapping}/apply", json=activation_request(receipt))
    assert applied["disposition"] == "accepted"
    updated = await request_json(client, "GET", mapping)
    assert (updated["schema_version"], updated["status"], updated["policy"]["destination"]) == (
        2,
        "paused",
        selected["destination"],
    )
    resumed = await request_json(
        client, "POST", f"{mapping}/resume", json=command(updated["control_revision"])
    )
    assert resumed["disposition"] == "active" and resumed["run_id"] is None


@pytest.fixture
async def historical(
    producer,
    worker,
    source_files,
    folder_roles,
    source_database,
    managed_originals,
    minio,
    tmp_path,
    monkeypatch,
):
    subject = ("tenant", "issuer|alice", producer.run_id)
    assert await worker.run_once(*subject) in {"running", "reconciling"}
    claimed = await claim_native(SimpleNamespace(producer=producer, files=source_files))
    writer = folder_roles["KOINON_CANON_DATABASE_URL"].set(drivername="postgresql+asyncpg")
    with source_database[2].begin() as migration:
        migration.exec_driver_sql("SELECT canon_revision.enforce_writers(true)")
    registry = producer.review.context.get_bean(DataSourceRegistry)
    native = registry.register("adopted_source_native", writer.render_as_string(hide_password=False))
    registry.add_customizer(TenantGucCustomizer(native.name), datasource=native.name)
    monkeypatch.setenv("FLYCANON_OBJECT_STORE_LOCALFS_ROOT", str(tmp_path / "native-originals"))
    port, _, _ = await document_pipeline(claimed, native, tmp_path, create_schema=False)
    port.retained = SimpleNamespace(get=managed_originals)
    input_path = tmp_path / producer.entry.name
    input_path.write_bytes(producer.entry.content)
    receipt = await port.execute_file(claimed.lease, input_path)
    await port.acknowledge(claimed.lease, receipt)
    assert await worker.run_once(*subject) == "succeeded"
    with source_database[2].connect() as db:
        key, version = db.exec_driver_sql(
            "SELECT key,version_id FROM koinon_content_original_versions WHERE attempt_id=%s",
            (receipt.source_attempt_id,),
        ).one()
    at_version = {"Bucket": "retained-bucket", "Key": key, "VersionId": version}
    assert minio[0].get_object_legal_hold(**at_version)["LegalHold"]["Status"] == "ON"
    with closing(minio[0].get_object(**at_version)["Body"]) as retained:
        assert retained.read() == producer.entry.content
    return claimed, receipt, key


def assert_read_denied(response, status, code):
    assert (response.status_code, response.json()["code"]) == (status, code)
    assert b"%PDF-" not in response.content


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_resumed_pdf_original_read_enforces_current_source_access(
    producer,
    historical,
    denied_drive_items,
    folder_process,
    folder_roles,
    workbook_verifiers,
    provider_http,
    worker,
):
    claimed, receipt, _ = historical
    verifier, paused = workbook_verifiers
    worker.adoption = verifier
    selected = {
        "reader_source_connections": [
            {"provider": "google_drive", "connection_id": producer.selected.connection_id}
        ]
    }
    base = f"https://koinon.test/bff/api/v1/tenants/tenant/documents/{claimed.lease.asset_id}/versions"
    route = f"{base}/{receipt.source_version_id}/original/read"
    async with folder_process("worker"), folder_process("api") as api, public_client(api) as client:
        set_verifier(api, paused)
        await upgrade(client, producer)
        report, item = await run_folder(
            client, worker, producer, folder_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
        )
        assert report["completion_outcome"] == "no_changes"
        assert item["last_publication"]["remote_version"] == producer.entry.version
        provider_http.requests.clear()
        response = await client.post(route, json=selected)
        assert response.status_code == 200, response.text
        assert response.content == producer.entry.content
        assert any(
            method == "GET" and path.endswith(f"/files/{producer.entry.id}")
            for method, path, _ in provider_http.requests
        )
        wrong_version = await client.post(f"{base}/{uuid4()}/original/read", json=selected)
        assert_read_denied(wrong_version, 503, "SOURCE_UNAVAILABLE")
        missing = await client.post(route, json={"reader_source_connections": []})
        assert_read_denied(missing, 409, "SOURCE_RECONNECT_REQUIRED")
        denied_drive_items.add(producer.entry.id)
        provider_http.requests.clear()
        denied = await client.post(route, json=selected)
        assert_read_denied(denied, 403, "SOURCE_ACCESS_DENIED")
        assert ("GET", f"/drive/v3/files/{producer.entry.id}") in [
            (method, path) for method, path, _ in provider_http.requests
        ]
        denied_drive_items.clear()
        provider_http.remove(producer.entry.id)
        removed = await client.post(route, json=selected)
        assert_read_denied(removed, 503, "SOURCE_UNAVAILABLE")
        provider_http.put(producer.entry)
        restored = await client.post(route, json=selected)
        assert restored.status_code == 200 and restored.content == producer.entry.content
        connection = (
            "https://koinon.test/bff/api/v1/tenants/tenant/content-sources/connections/"
            f"{producer.selected.connection_id}"
        )
        current = await request_json(client, "GET", connection)
        disconnected = await request_json(
            client, "POST", f"{connection}/disconnect", json={"expected_revision": current["revision"]}
        )
        assert disconnected["status"] == "disconnected"
        disconnected_read = await client.post(route, json=selected)
        assert_read_denied(disconnected_read, 403, "SOURCE_ACCESS_DENIED")
