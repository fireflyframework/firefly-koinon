# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A restricted child recovers a real source publication through its supervisor."""

import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace

import psycopg
import pytest
from folder_processing_fixture import configure_claimed_source
from psycopg import sql
from psycopg.types.json import Json
from sqlalchemy import text
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_sync_execution_postgres import claim_native, document_native
from test_folder_sync_execution_postgres import mixed_intake as mixed_intake
from test_folder_sync_execution_postgres import real_document_receipt as real_document_receipt
from test_mapping_policy_service import empty_listing as empty_listing
from test_mapping_review import review as mapping_review  # noqa: F401
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_migration_postgres import process_role_urls
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import producer as producer
from test_sync_publication_service import source_files as original_files  # noqa: F401

from koinon.integrations.content_sources.errors import SourceError
from koinon.knowledge.bulk.settings import BulkSettings
from koinon.knowledge.bulk.worker import BulkWorker, claimed_child_environment
from koinon.workers.admission import WorkAdmission, WorkAdmissionSettings


@pytest.fixture
async def review(mapping_review):  # noqa: F811
    # The shared mapping fixture uses bare native settings. Bind the normal product
    # profile before the source policy is accepted, as happens at production startup.
    from flycanon.config import CanonSettings
    from flycanon.core.configuration import CanonCoreConfiguration
    from flyquery.config import FlyquerySettings
    from flyquery.core.configuration import FlyqueryConfiguration
    from pyfly.core import Config

    profile = Config({"koinon": {"knowledge": {"ingestion": {}}}})
    for kind, factory in (
        (CanonSettings, CanonCoreConfiguration()),
        (FlyquerySettings, FlyqueryConfiguration()),
    ):
        source = factory.settings(None, None, profile)
        target = mapping_review.context.get_bean(kind)
        for field in kind.model_fields:
            if getattr(target, field) != getattr(source, field):
                setattr(target, field, getattr(source, field))
    return mapping_review


@contextmanager
def child_profile(source_database, tmp_path, monkeypatch, retention):
    with process_role_urls(source_database[0], tmp_path, monkeypatch, native_ack=True) as urls:
        configure_claimed_source(monkeypatch, urls, tmp_path, retention)
        monkeypatch.setenv("PYFLY_KOINON_CONTENT_SOURCES_ENABLED", "true")
        monkeypatch.setenv("PYFLY_KOINON_CONTENT_SOURCES_SYNCHRONIZATION_ENABLED", "true")
        monkeypatch.setenv("FLYCANON_PII_POLICY", "disabled")
        monkeypatch.setenv("FLYQUERY_PII_SCANNER", "disabled")
        monkeypatch.setenv("PYFLY_KOINON_CONTENT_SOURCES_MASTER_KEY", "supervisor-only-test-sentinel")
        env = claimed_child_environment()
        assert "PYFLY_KOINON_CONTENT_SOURCES_MASTER_KEY" not in env
        assert "KOINON_ANSWER_PUBLISHER_DATABASE_URL" not in env
        yield env


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
async def test_restricted_child_recovers_source_document_with_live_permission(
    real_document_receipt,
    source_database,
    tmp_path,
    monkeypatch,
):
    current = real_document_receipt
    lease, queue = current.lease, current.queue
    retention = current.port.retained.get().resource.settings
    with child_profile(source_database, tmp_path, monkeypatch, retention) as env:
        worker = BulkWorker(queue, BulkSettings(), WorkAdmission(WorkAdmissionSettings()))
        checks = len(current.producer.checks)

        async def run(channel, descriptors):
            executor = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-B",
                "-m",
                "koinon.knowledge.bulk.worker",
                "--claimed-item",
                lease.item_id,
                "--worker",
                lease.worker_id,
                "--attempt",
                str(lease.attempt),
                "--deadline-seconds",
                "90",
                "--lease-expires-at",
                lease.expires_at.isoformat(),
                env={**env, **channel},
                pass_fds=descriptors,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                _, error = await asyncio.wait_for(executor.communicate(), 100)
            finally:
                if executor.returncode is None:
                    executor.kill()
                    await executor.wait()
            return executor.returncode, error.decode()[-2400:]

        async def revoked():
            raise SourceError("access_denied")

        code, message = await run({}, ())
        assert code == 1 and "Source publication authority changed" in message
        assert len(current.producer.checks) == checks
        current.producer.changed["during"] = revoked
        async with worker._authority_channel(lease) as (channel, descriptors):
            code, message = await run(channel, descriptors)
        assert code == 1 and "Source publication authority changed" in message
        assert len(current.producer.checks) > checks
        current.producer.changed["during"] = None
        with source_database[2].begin() as connection:
            connection.execute(
                text("UPDATE lattice_jobs SET lease_until=now() WHERE id=:job"), {"job": lease.job_id}
            )
        checks = len(current.producer.checks)
        async with worker._authority_channel(lease) as (channel, descriptors):
            code, message = await run(channel, descriptors)
        assert code == 1 and "lease" in message.lower()
        assert len(current.producer.checks) == checks
        with source_database[2].begin() as connection:
            connection.execute(
                text("UPDATE lattice_jobs SET lease_until=:expiry WHERE id=:job"),
                {"job": lease.job_id, "expiry": lease.expires_at},
            )
        await worker.supervise(lease)
        with source_database[2].connect() as connection:
            result = connection.execute(
                text("SELECT status,error FROM lattice_jobs WHERE id=:job"), {"job": lease.job_id}
            ).one()
        assert result == ("succeeded", None), result
        assert len(current.producer.checks) > checks


@pytest.fixture
async def embedding_endpoint():
    from aiohttp import web

    texts = []

    async def embed(request):
        body = await request.json()
        assert body["model"] == "embedding"
        texts.extend(body["input"])
        return web.json_response({"embeddings": [[1.0] * 64 for _ in body["input"]]})

    application = web.Application()
    application.router.add_post("/api/embed", embed)
    runner = web.AppRunner(application)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        yield f"http://127.0.0.1:{runner.addresses[0][1]}", texts
    finally:
        await runner.cleanup()


@pytest.fixture
async def source_files(original_files, embedding_endpoint, source_database):  # noqa: F811
    from koinon.knowledge.connections.service import embedding_fingerprint

    address, _ = embedding_endpoint
    provider = SimpleNamespace(id="embedding", kind="ollama", base_url=address)
    fingerprint = embedding_fingerprint(provider, "embedding", 64, 64)
    with source_database[2].begin() as connection:
        connection.execute(
            text("UPDATE koinon_providers SET base_url=:url WHERE id='embedding'"), {"url": address}
        )
        connection.execute(
            text(
                "UPDATE koinon_knowledge_connections SET dimensions=64,storage_dimensions=64,"
                "space_id='source-set',embedding_fingerprint=:fp WHERE id='embedding'"
            ),
            {"fp": fingerprint},
        )
    return original_files


def embedding_witness_parameters(admin, lease):
    fingerprint, profile = admin.execute(
        "SELECT c.embedding_fingerprint,s.config_fingerprint "
        "FROM koinon_knowledge_connections c JOIN canon_embedding_sets s ON s.tenant_id=c.tenant_id "
        "WHERE c.id='embedding' AND s.id='source-set'"
    ).fetchone()
    return (
        lease.item_id,
        lease.worker_id,
        lease.attempt,
        lease.tenant_id,
        "documents.embedding",
        ["source-set", "profile:" + profile],
        fingerprint,
    )


def check_embedding_witness(admin, role, parameters, *, conflict):
    with admin.transaction(force_rollback=True):
        if conflict:
            admin.execute(
                "INSERT INTO lattice_audit(id,tenant_id,subject,action,details,created_at) "
                "VALUES('prior-embedding',%s,'test','knowledge.connection.saved',%s,now())",
                (
                    parameters[3],
                    Json(
                        dict(role=parameters[4], space_id=parameters[5][1], embedding_fingerprint="different")
                    ),
                ),
            )
        admin.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), admin.transaction():
            admin.execute("SELECT details FROM lattice_audit LIMIT 1")
        witness = "SELECT public.koinon_claimed_embedding_conflict(%s,%s,%s,%s,%s,%s,%s)"
        assert admin.execute(witness, parameters).fetchone() == (conflict,)
        for index, other in (
            (0, "other-item"),
            (1, "other-worker"),
            (2, parameters[2] + 1),
            (3, "other-tenant"),
            (4, "other-role"),
            (5, ["other-space"]),
            (6, "other-fingerprint"),
        ):
            altered = list(parameters)
            altered[index] = other
            assert admin.execute(witness, altered).fetchone() == (None,)


@asynccontextmanager
async def composed_supervisor(producer, monkeypatch):
    from pyfly.session.ports.outbound import SessionStore

    from koinon.app import create_application
    from koinon.integrations.content_sources.provider_ports import ContentSourceFactory
    from koinon.integrations.content_sources.settings import ContentSourceSettings
    from koinon.knowledge.bulk.worker import claimed_child_configuration
    from koinon.operations.configuration import environment_configuration

    account = producer.review.context.get_bean(ContentSourceSettings)
    monkeypatch.setenv("KOINON_DATABASE_URL", os.environ["KOINON_ANSWER_PUBLISHER_DATABASE_URL"])
    monkeypatch.setenv("PYFLY_KOINON_CONTENT_SOURCES_MASTER_KEY", account.master_key)
    values = claimed_child_configuration(environment_configuration(), role="supervisor")
    values["koinon"].setdefault("content_sources", {})["providers"] = account.providers
    context = create_application(values, role="supervisor").state.context
    await context.start()
    try:
        from koinon.integrations.content_sources.sessions import SourceBrowserSessions

        assert not context.container.contains_type(SessionStore)
        assert not context.container.contains_type(SourceBrowserSessions)
        transport = context.get_bean(ContentSourceFactory)
        monkeypatch.setattr(
            transport, "source", producer.review.context.get_bean(ContentSourceFactory).source
        )
        yield context
    finally:
        await context.stop()


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
async def test_supervisor_publishes_a_new_source_document_in_its_restricted_child(
    mixed_intake, source_database, tmp_path, monkeypatch, managed_originals, embedding_endpoint
):
    for _ in range(2):
        current = await claim_native(mixed_intake)
        if current.lease.mode == "document":
            break
    lease = current.lease
    assert lease.mode == "document"
    await document_native(current, source_database, tmp_path)
    with source_database[2].begin() as connection:
        connection.execute(
            text("UPDATE canon_embedding_sets SET provider='ollama',model='embedding' WHERE id='source-set'")
        )
    monkeypatch.setenv("KOINON_ASSISTANTS_ALLOWED_PROVIDER_HOSTS", json.dumps(["127.0.0.1"]))
    retention = managed_originals().resource.settings
    uri = source_database[0].set(drivername="postgresql").render_as_string(hide_password=False)
    with child_profile(source_database, tmp_path, monkeypatch, retention) as env:
        role = env["KOINON_CLAIMED_DATABASE_ROLE"]
        with psycopg.connect(uri, autocommit=True) as admin:
            parameters = embedding_witness_parameters(admin, lease)
            for conflict in (False, True):
                check_embedding_witness(admin, role, parameters, conflict=conflict)

            def other_jobs():
                return admin.execute(
                    "SELECT id,status,attempts,worker_id,lease_until,result FROM lattice_jobs "
                    "WHERE id<>%s ORDER BY id",
                    (lease.job_id,),
                ).fetchall()

            unrelated = other_jobs()
            assert unrelated
            async with composed_supervisor(current.producer, monkeypatch) as context:
                worker = context.get_bean(BulkWorker)
                checks = len(current.producer.checks)

                async def revoked():
                    raise SourceError("access_denied")

                current.producer.changed["during"] = revoked
                with pytest.raises(SourceError, match="access_denied"):
                    await worker.queue.check(lease)
                assert len(current.producer.checks) > checks
                current.producer.changed["during"] = None
                # The supervisor takes the next lease itself, just as it does after a process restart.
                admin.execute(
                    "UPDATE lattice_jobs SET lease_until=clock_timestamp() WHERE id=%s", (lease.job_id,)
                )
                worker.settings.worker_enabled = True
                await worker.tick()
            assert other_jobs() == unrelated
            check_embedding_witness(admin, role, parameters, conflict=None)
    with source_database[2].connect() as connection:
        result = connection.execute(
            text("SELECT status,error,attempts FROM lattice_jobs WHERE id=:job"), {"job": lease.job_id}
        ).one()
    assert result == ("succeeded", None, lease.attempt + 1), result
    assert any("Complete mixed folder document." in text for text in embedding_endpoint[1])


@pytest.mark.integration
@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
@pytest.mark.parametrize("producer", ["mixed"], indirect=True)
async def test_reloaded_child_profile_is_checked_before_a_queued_folder_lease(
    mixed_intake, source_database, tmp_path, monkeypatch, managed_originals
):
    from sqlalchemy.engine import make_url

    from koinon.knowledge.bulk.worker import ClaimedFileProfileCheck

    retention = managed_originals().resource.settings
    with child_profile(source_database, tmp_path, monkeypatch, retention):
        async with composed_supervisor(mixed_intake.producer, monkeypatch) as context:
            worker = context.get_bean(BulkWorker)
            worker.settings.worker_enabled = True
            file = tmp_path / "claimed.json"
            monkeypatch.setenv("KOINON_CLAIMED_CONFIG_FILE", str(file))
            native = make_url(os.environ["KOINON_CANON_DATABASE_URL"]).set(drivername="postgresql+asyncpg")
            monkeypatch.delenv("KOINON_CANON_DATABASE_URL")

            def profile(url):
                file.write_text(
                    json.dumps(
                        {
                            "pyfly": {
                                "data": {
                                    "relational": {
                                        "datasources": {
                                            "canon": {"url": url.render_as_string(hide_password=False)}
                                        }
                                    }
                                }
                            }
                        }
                    )
                )

            def jobs():
                with source_database[2].connect() as session:
                    return session.execute(
                        text(
                            "SELECT id,status,attempts FROM lattice_jobs "
                            "WHERE kind='knowledge.bulk.intake' ORDER BY id"
                        )
                    ).all()

            before = jobs()
            assert before and all(status == "queued" and attempts == 0 for _, status, attempts in before)
            profile(native.set(host="localhost"))
            await context.get_bean(ClaimedFileProfileCheck).check(claimed_child_environment())
            profile(native.set(database="postgres"))
            with pytest.raises(ValueError, match="claimed.*same PostgreSQL database"):
                await worker.tick()
            assert jobs() == before

            profile(native.set(database=native.database + "_absent"))
            with pytest.raises(ValueError, match="unavailable") as failure:
                await worker.tick()
            assert native.password not in str(failure.value)
            assert jobs() == before

            # Accept both isolated child connections and withhold the PostgreSQL handshake.
            connections = []

            def hold_connection(reader, writer):
                connections.append(writer)

            async with await asyncio.start_server(hold_connection, "127.0.0.1", 0) as stalled:
                try:
                    profile(native.set(host="127.0.0.1", port=stalled.sockets[0].getsockname()[1]))
                    with pytest.raises(ValueError, match="timed out"):
                        await worker.tick()
                    assert len(connections) == 2
                    assert jobs() == before
                finally:
                    for writer in connections:
                        writer.close()
                        await writer.wait_closed()

            async def revoke_grant():
                with source_database[2].begin() as session:
                    session.execute(
                        text("UPDATE koinon_content_connections SET revision=revision+1 WHERE id=:id"),
                        {"id": mixed_intake.producer.review.connection.id},
                    )

            profile(native)
            mixed_intake.producer.changed["during"] = revoke_grant
            with pytest.raises(SourceError, match="authority_changed"):
                await worker.tick()
            after = jobs()
            changed = [row for row in after if row not in before]
            assert len(changed) == 1 and changed[0][1:] == ("running", 1)
            with source_database[2].connect() as session:
                assert (
                    session.execute(
                        text("SELECT count(*) FROM koinon_bulk_items WHERE receipt_json IS NOT NULL")
                    ).scalar_one()
                    == 0
                )
