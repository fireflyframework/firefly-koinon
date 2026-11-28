# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Public mixed-folder activation over a provider HTTP feed, PostgreSQL and MinIO.

With the product test environment, Docker and KOINON_CONTENT_SOURCES_TEST_PG_URL,
run the folder activation and scheduling tests from the repository root with::

    python -m pytest \
        backend/tests/integrations/content_sources/test_folder_activation_journey_postgres.py

The release gate exercises both enforced and unenforced native writers.
"""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import datetime
from io import BytesIO
from multiprocessing import get_context
from uuid import uuid4

import httpx
import pytest
from provider_http_fixture import PDF, WORKBOOK, Entry, Provider
from provider_http_fixture import provider_http as provider_http
from pyfly.kernel import PyFlyException
from pyfly.security.oauth2.session_security_filter import OAuth2SessionSecurityFilter
from pyfly.session.filter import SessionFilter
from pyfly.session.ports.outbound import SessionStore
from pyfly.web.adapters.starlette.app import create_app
from pyfly.web.adapters.starlette.errors import global_exception_handler
from pyfly.web.adapters.starlette.filter_chain import WebFilterChainMiddleware
from test_connection_lifecycle import begin, complete
from test_connection_lifecycle import lifecycle as lifecycle
from test_mapping_review import review as review
from test_source_migration_postgres import process_role_urls
from test_source_migration_postgres import source_database as source_database

from koinon.app import create_application
from koinon.integrations.content_sources.mapping_dtos import CalendarSchedule
from koinon.integrations.content_sources.provider_ports import ContentSourceFactory
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.sync_scheduler import SourceScheduler
from koinon.integrations.content_sources.sync_worker import SourceSyncWorker


@asynccontextmanager
async def public_client(context):
    app = create_app(context=context, actuator_enabled=False)
    app.add_exception_handler(PyFlyException, global_exception_handler)

    app.add_middleware(
        WebFilterChainMiddleware,
        filters=[SessionFilter(context.get_bean(SessionStore)), OAuth2SessionSecurityFilter()],
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        cookies={"PYFLY_SESSION": "browser-a"},
        base_url="https://koinon.test/bff/api/v2/tenants/tenant/content-sources/",
    ) as client:
        handshake = await client.get("capabilities")
        assert handshake.status_code == 200, handshake.text
        client.headers["X-XSRF-TOKEN"] = client.cookies["XSRF-TOKEN"]
        yield client


def mixed_folder(provider):
    import pymupdf
    from openpyxl import Workbook

    with pymupdf.open() as document:
        document.new_page().insert_text((72, 72), "Quarterly finance report")
        pdf = document.tobytes()
    guide = Entry("guide", "Guide.pdf", "selected", PDF, pdf)
    output = BytesIO()
    workbook = Workbook()
    workbook.active.append(["Account", "Total"])
    workbook.active.append(["Services", 25])
    workbook.save(output)
    workbook.close()
    budget = Entry("budget", "Budget.xlsx", "selected", WORKBOOK, output.getvalue())
    provider.put(guide)
    provider.put(budget)
    return guide, budget


async def review_folder(
    client, selection, *, expected_items=frozenset({("Guide.pdf", "document"), ("Budget.xlsx", "dataset")})
):
    capabilities = await client.get("capabilities")
    assert capabilities.status_code == 200, capabilities.text
    policy = {
        **selection.model_dump(mode="json", exclude={"mode", "formats", "schema_version"}),
        "schema_version": 2,
        "source_kind": "folder",
        "processing_policy": {
            "kind": "by_file_type",
            "routing_revision": capabilities.json()["folder_processing"]["routing_revision"],
            "included_formats": [".pdf", ".xlsx"],
        },
    }
    response = await client.post("mapping-validations", json={**policy, "operation_id": str(uuid4())})
    assert response.status_code == 201, response.text
    check = response.json()
    path = f"mapping-validations/{check['validation_id']}"
    for _ in range(10):
        if check["state"] == "complete":
            break
        response = await client.post(
            f"{path}/continue",
            json={"expected_revision": check["revision"], "continuation_token": check["continuation_token"]},
        )
        assert response.status_code == 200, response.text
        check = response.json()
    assert check["state"] == "complete", check
    preview = await client.get(f"{path}/items")
    assert preview.status_code == 200, preview.text
    assert {(item["name"], item["resolved_mode"]) for item in preview.json()["items"]} == expected_items
    response = await client.post(
        "mapping-reviews",
        json={**policy, "operation_id": str(uuid4()), "validation_id": check["validation_id"]},
    )
    assert response.status_code == 201, response.text
    return response.json()


def folder_worker_context(config, provider_port):
    context = create_application(config, role="worker").state.context
    if provider_port is not None:
        provider = Provider()
        provider.port = provider_port
        context.get_bean(ContentSourceFactory).source = provider.source
    return context


def serve_folder_worker(config, control, verifier_socket, provider_port=None, *, dispatch_sources=True):
    """Run the production worker with its own transaction registry and process lifecycle."""

    async def serve():
        context = folder_worker_context(config, provider_port)
        if verifier_socket is not None:
            import os

            from koinon.integrations.content_sources.folder_policy_upgrades import UpgradeVerifier
            from koinon.integrations.content_sources.folder_upgrade_worker_socket import (
                OperationVerifierClient,
            )

            # Both local test processes run as the invoking user. Check that exact socket peer.
            context.container.register_instance(
                UpgradeVerifier, OperationVerifierClient(verifier_socket, expected_uid=os.getuid())
            )
        try:
            await context.start()
            if not dispatch_sources:
                # The foreground worker owns source runs. This process still serves readiness and upgrades.
                dispatcher = context.get_bean(SourceSyncWorker)
                dispatcher.settings = replace(dispatcher.settings, synchronization_enabled=False)
            control.send("started")
            await asyncio.to_thread(control.recv)
        finally:
            await context.stop()

    try:
        asyncio.run(serve())
    finally:
        control.close()


@asynccontextmanager
async def running_folder_worker(config, verifier_socket, provider_port, *, dispatch_sources=True):
    processes = get_context("spawn")
    parent, child = processes.Pipe()
    process = processes.Process(
        target=serve_folder_worker,
        args=(config, child, verifier_socket, provider_port),
        kwargs={"dispatch_sources": dispatch_sources},
    )
    process.start()
    child.close()
    try:
        assert await asyncio.to_thread(parent.poll, 45), "Worker did not finish startup"
        assert parent.recv() == "started"
        yield
    finally:
        try:
            if process.is_alive():
                parent.send("stop")
        except (BrokenPipeError, OSError):
            pass
        finally:
            parent.close()
        await asyncio.to_thread(process.join, 15)
        if process.is_alive():
            process.terminate()
            await asyncio.to_thread(process.join, 5)
        assert process.exitcode == 0, f"Worker exited with status {process.exitcode}"


@pytest.fixture
def folder_roles(source_database, tmp_path, monkeypatch):
    with process_role_urls(source_database[0], tmp_path, monkeypatch, native_ack=True) as roles:
        yield roles


async def configure_folder_ingestion(review, address):
    from koinon.assistants.entities import Provider as ModelProvider
    from koinon.knowledge.connections.entities import KnowledgeConnection
    from koinon.knowledge.connections.service import embedding_fingerprint
    from koinon.security.authority import primary_authority

    provider = ModelProvider(
        id="folder-embedding",
        tenant_id="tenant",
        name="Folder ingestion",
        kind="ollama",
        base_url=address,
        model_ids=["embedding"],
        enabled=True,
        revision=1,
        validated_revision=1,
    )
    async with primary_authority(read_only=False):
        session = review.records._require_session()
        session.add(provider)
        await session.flush()
        for domain in ("documents", "structured"):
            role = f"{domain}.embedding"
            session.add(
                KnowledgeConnection(
                    id=f"folder-{domain}",
                    tenant_id="tenant",
                    workspace_id=None,
                    scope_key="",
                    domain=domain,
                    role=role,
                    mode="provider",
                    provider_id=provider.id,
                    model_id="embedding",
                    dimensions=64,
                    storage_dimensions=64,
                    space_id="folder-embedding",
                    embedding_fingerprint=embedding_fingerprint(provider, "embedding", 64, 64),
                    created_by="operator",
                    updated_by="operator",
                )
            )


@pytest.fixture
async def folder_process(folder_roles, review, provider_http, managed_originals, monkeypatch, tmp_path):
    """Build fresh source processes over shared deployment roles and retained originals."""
    monkeypatch.setenv("FLYQUERY_OBJECT_STORE_BASE", str(tmp_path / "structured"))
    roles = folder_roles
    factory = review.context.get_bean(ContentSourceFactory)
    monkeypatch.setattr(factory, "source", provider_http.source)

    def connection(key):
        return roles[key].set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)

    @asynccontextmanager
    async def start(role, *, verifier_socket=None, configure=None, dispatch_sources=True):
        primary = "KOINON_DATABASE_URL" if role == "api" else "KOINON_ANSWER_PUBLISHER_DATABASE_URL"
        config = {
            "pyfly": {
                "banner": {"mode": "off"},
                "eda": {"provider": "memory"},
                "data": {
                    "relational": {
                        "enabled": True,
                        "ddl-auto": "none",
                        "url": connection(primary),
                        "datasources": {
                            name.lower(): {
                                "url": connection(f"KOINON_{name}_DATABASE_URL"),
                                "ddl-auto": "none",
                            }
                            for name in ("CANON", "CANON_ADMIN", "STRUCTURED", "STRUCTURED_ADMIN")
                        },
                    }
                },
            },
            "koinon": {
                "process": {"role": role},
                "answers": {
                    "release_proofs": {
                        "enabled": False,
                        "api_role": roles["KOINON_DATABASE_URL"].username,
                        "publisher_role": roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"].username,
                    }
                },
                "content_sources": {
                    **asdict(review.context.get_bean(ContentSourceSettings)),
                    "enabled": True,
                    "synchronization_enabled": True,
                },
                "knowledge": {"ingestion": {}},
            },
        }
        config["koinon"]["security"] = {
            "issuer": "https://identity.invalid",
            "jwks_uri": "https://identity.invalid/keys",
            "client_id": "folder-worker",
            "api_audience": "api",
            "authorization_uri": "https://identity.invalid/authorize",
            "token_uri": "https://identity.invalid/token",
            "redirect_uri": "http://127.0.0.1/callback",
        }
        config["koinon"]["storage"] = {"retained-originals": asdict(managed_originals().resource.settings)}
        config["koinon"]["mcp"] = {"enabled": False}
        if configure is not None:
            configure(config)
        if role == "worker":
            async with running_folder_worker(
                config, verifier_socket, provider_http.port, dispatch_sources=dispatch_sources
            ):
                yield
            return
        context = create_application(config, role="api").state.context
        context.container.register_instance(ContentSourceFactory, factory)
        context.container.register_instance(SessionStore, review.context.get_bean(SessionStore))
        try:
            await context.start()
            yield context
        finally:
            await context.stop()

    from aiohttp import web
    from aiohttp.test_utils import TestServer

    async def embed(request):
        payload = await request.json()
        assert payload["model"] == "embedding"
        return web.json_response({"embeddings": [[1.0] * 64 for _ in payload["input"]]})

    embedding = web.Application()
    embedding.router.add_post("/api/embed", embed)
    async with TestServer(embedding) as server:
        await configure_folder_ingestion(review, str(server.make_url("/")).rstrip("/"))
        yield start


@pytest.fixture
async def folder_api(folder_process):
    async with folder_process("api") as context:
        yield context


def activation_request(receipt):
    return {
        "operation_id": str(uuid4()),
        "expected_revision": receipt["result_policy_revision"],
        "review_id": receipt["policy_id"],
        "review_digest": receipt["review_digest"],
    }


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_unavailable_installation_preserves_review_without_starting_a_folder_run(
    folder_api, review, provider_http, minio
):
    def retained_versions():
        pages = minio[0].get_paginator("list_object_versions").paginate(Bucket="retained-bucket")
        return {
            (entry["Key"], entry["VersionId"])
            for page in pages
            for kind in ("Versions", "DeleteMarkers")
            for entry in page.get(kind, ())
        }

    before = retained_versions()
    mixed_folder(provider_http)
    async with public_client(folder_api) as browser:
        receipt = await review_folder(browser, review.request)
        mapping = f"mappings/{receipt['mapping_id']}"
        activation = activation_request(receipt)
        response = await browser.post(f"{mapping}/apply", json=activation)
        assert response.status_code == 503, response.text
        assert response.json()["code"] == "SOURCE_PROCESSING_UNAVAILABLE"
    async with public_client(folder_api) as reopened:
        again = await reopened.post(f"{mapping}/apply", json=activation)
        assert again.status_code == 503, again.text
        assert again.json()["code"] == "SOURCE_PROCESSING_UNAVAILABLE"
        result = await reopened.get(f"operations/{receipt['operation_id']}?action=review")
        assert result.status_code == 200, result.text
        assert result.json()["receipt"] == receipt
        history = await reopened.get(f"{mapping}/runs")
        assert history.status_code == 200, history.text
        assert history.json()["items"] == []
    assert not any(query.get("alt") == "media" for _, _, query in provider_http.requests)
    assert retained_versions() == before


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_new_folder_activation_survives_worker_shutdown(
    folder_process, source_database, review, provider_http
):
    """A new folder starts via the API, and existing receipts survive worker shutdown."""
    with source_database[2].begin() as migration:
        migration.exec_driver_sql("SELECT canon_revision.enforce_writers(true)")
        migration.exec_driver_sql("SELECT structured_revision.enforce_writers(true)")
    mixed_folder(provider_http)
    async with folder_process("worker"), folder_process("api") as api, public_client(api) as browser:
        with source_database[2].connect() as database:
            observations = database.exec_driver_sql(
                "SELECT reason, native_epochs FROM koinon_folder_worker_readiness"
            ).all()
        assert any(
            row.reason is None and {"document", "dataset"} <= row.native_epochs.keys() for row in observations
        ), observations
        capabilities = (await browser.get("capabilities")).json()
        assert capabilities["folder_creation_available"]
        review_receipt = await review_folder(browser, review.request)
        mapping = f"mappings/{review_receipt['mapping_id']}"
        activation = activation_request(review_receipt)
        applied = await browser.post(f"{mapping}/apply", json=activation)
        assert applied.status_code == 200, applied.text
        apply_receipt = applied.json()
        assert apply_receipt["disposition"] == "accepted"
        details = await browser.get(mapping)
        assert details.status_code == 200, details.text
        sync = {"operation_id": str(uuid4()), "expected_revision": details.json()["control_revision"]}
        response = await browser.post(f"{mapping}/sync", json=sync)
        assert response.status_code == 200, response.text
        queued = response.json()
        assert queued["disposition"] == "queued"
        run_id = queued["run_id"]
        assert run_id

    async with folder_process("api") as restarted, public_client(restarted) as reopened:
        availability = await reopened.get("capabilities")
        assert availability.status_code == 200, availability.text
        assert availability.json()["folder_creation_available"] is False
        for action, request, receipt in (("apply", activation, apply_receipt), ("sync", sync, queued)):
            replay = await reopened.post(f"{mapping}/{action}", json=request)
            assert replay.status_code == 200, replay.text
            assert replay.json() == receipt
            operation = await reopened.get(f"{mapping}/operations/{request['operation_id']}?action={action}")
            assert operation.status_code == 200, operation.text
            assert operation.json()["receipt"] == receipt
        status = await reopened.get(f"runs/{run_id}")
        assert status.status_code == 200, status.text
        assert status.json()["mapping_id"] == review_receipt["mapping_id"]
        history = await reopened.get(f"{mapping}/runs")
        assert history.status_code == 200, history.text
        assert [run["id"] for run in history.json()["items"]] == [run_id]


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_worker_dispatches_existing_due_folder_calendar_on_startup(
    folder_process, source_database, review, provider_http
):
    engine = source_database[2]
    with engine.begin() as migration:
        migration.exec_driver_sql("SELECT canon_revision.enforce_writers(true)")
        migration.exec_driver_sql("SELECT structured_revision.enforce_writers(true)")
    mixed_folder(provider_http)
    selection = review.request.model_copy(
        update={"schedule": CalendarSchedule(kind="calendar", timezone="UTC", time="00:00")}
    )
    async with folder_process("api") as api, public_client(api) as browser:
        assert not api.container.contains_type(SourceScheduler)
        async with folder_process("worker"):
            receipt = await review_folder(browser, selection)
            mapping = f"mappings/{receipt['mapping_id']}"
            applied = await browser.post(f"{mapping}/apply", json=activation_request(receipt))
            assert applied.status_code == 200, applied.text

        # Restore a calendar occurrence missed while workers were offline.
        with engine.begin() as connection:
            due = connection.exec_driver_sql(
                "UPDATE koinon_content_sync_states SET next_run_at = next_run_at - interval '1 day', "
                "revision = revision + 1 WHERE mapping_id = %s RETURNING next_run_at",
                (receipt["mapping_id"],),
            ).scalar_one()
        assert due is not None
        async with folder_process("worker"):
            async with asyncio.timeout(45):
                while True:
                    history = await browser.get(f"{mapping}/runs")
                    assert history.status_code == 200, history.text
                    runs = history.json()["items"]
                    if runs:
                        break
                    await asyncio.sleep(0.2)
            assert [(run["mapping_id"], run["trigger_kind"]) for run in runs] == [
                (receipt["mapping_id"], "calendar")
            ]
            details = await browser.get(mapping)
            assert details.status_code == 200, details.text
            assert datetime.fromisoformat(details.json()["next_run_at"]) > due


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize(
    ("provider", "unsupported_file"),
    [("google_drive", False), ("sharepoint", False), ("onedrive", False), ("google_drive", True)],
)
async def test_restarted_worker_reads_change_feed_without_listing_folder(
    folder_process, source_database, review, provider_http, lifecycle, provider, unsupported_file
):
    with source_database[2].begin() as connection:
        connection.exec_driver_sql("SELECT canon_revision.enforce_writers(true)")
        connection.exec_driver_sql("SELECT structured_revision.enforce_writers(true)")

    async def sync(browser, mapping, *, expect_partial=False):
        details = await browser.get(mapping)
        assert details.status_code == 200, details.text
        queued = await browser.post(
            f"{mapping}/sync",
            json={"operation_id": str(uuid4()), "expected_revision": details.json()["control_revision"]},
        )
        assert queued.status_code == 200, queued.text
        async with asyncio.timeout(45):
            while True:
                response = await browser.get(f"runs/{queued.json()['run_id']}")
                assert response.status_code == 200, response.text
                run = response.json()
                if run["finished_at"] is not None:
                    break
                await asyncio.sleep(0.2)
        expected = ("partial", None) if expect_partial else ("succeeded", "no_changes")
        assert (run["status"], run["completion_outcome"]) == expected, run
        assert run["source_checked_at"] is not None
        details = await browser.get(mapping)
        assert details.status_code == 200, details.text
        operational = details.json()["operational"]
        checked = operational["last_complete_check"]
        assert checked["run_id"] == run["id"]
        if expect_partial:
            assert operational["last_successful_sync"] is None
        else:
            assert operational["last_successful_sync"]["run_id"] == run["id"]
        return run["id"], checked["kind"]

    selection = review.request
    if provider != "google_drive":
        service, settings, _, _ = lifecycle
        settings.providers[provider] = {
            **settings.providers["google_drive"],
            "tenant_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        }
        start, state = await begin(service, provider)
        connection = await complete(service, start, state)
        selection = selection.model_copy(update={"connection_id": connection.id})

    async with folder_process("api") as api, public_client(api) as browser:
        async with folder_process("worker"):
            receipt = await review_folder(browser, selection, expected_items=set())
            mapping = f"mappings/{receipt['mapping_id']}"
            applied = await browser.post(f"{mapping}/apply", json=activation_request(receipt))
            assert applied.status_code == 200, applied.text
            if unsupported_file:
                provider_http.put(
                    Entry("binary", "notes.bin", "selected", "application/octet-stream", b"notes")
                )
            initial, initial_kind = await sync(browser, mapping, expect_partial=unsupported_file)
            assert initial_kind == "full"
        since = len(provider_http.requests)
        async with folder_process("worker"):
            unchanged, unchanged_kind = await sync(browser, mapping)
            assert unchanged != initial
    reads = [(path, query) for method, path, query in provider_http.requests[since:] if method == "GET"]
    suffix, token = ("/changes", "pageToken") if provider == "google_drive" else ("/root/delta", "token")
    assert any(path.endswith(suffix) and query.get(token) for path, query in reads), reads
    assert all(
        not path.endswith(("/files", "/children", "/startPageToken", "/export", "/content"))
        and query.get("alt") != "media"
        for path, query in reads
    ), reads
    assert unchanged_kind == "changes"
