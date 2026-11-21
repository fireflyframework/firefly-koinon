# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Worker health reflects database time and reserved, version-bound probe objects."""

from uuid import uuid4

import pytest
from sqlalchemy import text
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_migration_postgres import source_database as source_database
from test_source_migration_postgres import upgrade_sources

pytestmark = pytest.mark.integration


def test_unconfigured_installation_cannot_report_a_native_epoch(source_database):
    _, _, engine = source_database
    upgrade_sources(engine)
    with engine.begin() as session:
        assert session.scalar(text("SELECT to_regprocedure('public.koinon_folder_publication_epochs()')"))
        assert session.scalar(text("SELECT public.koinon_folder_publication_epochs()")) == {}


def test_observation_times_and_worker_identity_come_from_the_database(source_database):
    _, _, engine = source_database
    upgrade_sources(engine)
    instance = uuid4()
    with engine.begin() as session:
        assert session.scalar(text("SELECT to_regclass('public.koinon_folder_worker_readiness')"))
        row = session.execute(
            text("""
            INSERT INTO public.koinon_folder_worker_readiness(instance_id,reason)
            VALUES(:instance,'worker_unavailable')
            RETURNING observation_id, worker_login=current_user,
                expires_at-observed_at=interval '90 seconds', database_oid=
                (SELECT oid FROM pg_database WHERE datname=current_database())
        """),
            {"instance": instance},
        ).one()
        assert all(row)
        updated = session.scalar(
            text("""
            UPDATE public.koinon_folder_worker_readiness SET reason='retention_unavailable'
            WHERE instance_id=:instance RETURNING observation_id
        """),
            {"instance": instance},
        )
        assert updated != row.observation_id


async def test_retention_reservation_is_once_only_and_recovers_the_exact_reference(
    source_sessions, source_database
):
    import psycopg
    from koinon_storage.retention import OriginalIdentity, RetainedVersion

    sessions, uri = source_sessions
    _, role, _ = source_database
    with psycopg.connect(uri) as owner:
        # Exercise the application adapter with the disposable worker's real login.
        from test_source_migration_postgres import load

        load("deploy/provision_roles.py").grant_folder_execution_role(owner, role, worker=True)
    from koinon.integrations.content_sources.folder_readiness_repository import bind_probe, reserve_probe

    route = "a" * 64
    async with sessions.begin() as session:
        first = await reserve_probe(session, route)
    async with sessions.begin() as session:
        retry = await reserve_probe(session, route)
    assert first.create and not retry.create and retry.operation_id == first.operation_id
    assert retry.reference is None
    original = OriginalIdentity(first.operation_id, "installation/retention-check-v1", 5, "c" * 64)
    reference = RetainedVersion(original, "https://one.example", "bucket", "object", "v-a")
    async with sessions.begin() as session:
        await bind_probe(session, route, first.operation_id, reference, created_now=True)
        created = await session.scalar(text("SELECT created_at FROM koinon_folder_retention_probes"))
    async with sessions.begin() as session:
        recovered = await reserve_probe(session, route)
        assert not recovered.create and recovered.reference == reference
        await bind_probe(session, route, first.operation_id, reference, created_now=False)
        assert await session.scalar(text("SELECT created_at FROM koinon_folder_retention_probes")) == created


@pytest.fixture
async def installed_readiness(source_database, tmp_path, monkeypatch):
    from types import SimpleNamespace

    import psycopg
    from koinon_storage.retention import OriginalIdentity, RetainedVersion
    from psycopg import sql
    from sqlalchemy.ext.asyncio import create_async_engine
    from test_source_migration_postgres import load, process_role_urls

    from koinon.integrations.content_sources.folder_execution_readiness import FolderExecutionRequirements
    from koinon.integrations.content_sources.folder_readiness_repository import (
        bind_probe,
        record_observation,
        reserve_probe,
    )

    target, _, _ = source_database
    route, routing = "a" * 64, "b" * 64
    processors = {"document": "d" * 64, "dataset": "e" * 64}
    requirements = FolderExecutionRequirements(routing, tuple(processors.items()), tuple(processors))
    with (
        process_role_urls(target, tmp_path, monkeypatch, native_ack=True) as urls,
        psycopg.connect(target.render_as_string(hide_password=False), autocommit=True) as admin,
    ):
        owner = admin.execute(
            "SELECT pg_get_userbyid(proowner) FROM pg_proc "
            "WHERE oid='public.koinon_hold_claimed_native_publication()'::regprocedure"
        ).fetchone()[0]
        provision = load("deploy/provision_roles.py")
        api_url = urls["KOINON_DATABASE_URL"]
        worker_url = urls["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
        api = create_async_engine(api_url.set(drivername="postgresql+asyncpg"))
        worker = create_async_engine(worker_url.set(drivername="postgresql+asyncpg"))
        try:
            for url, write in ((api_url, False), (worker_url, True)):
                provision.grant_folder_execution_role(admin, url.username, worker=write, check=True)
            for domain in ("canon", "structured"):
                admin.execute(
                    sql.SQL("SELECT {}.enforce_writers(true)").format(sql.Identifier(domain + "_revision"))
                )
            instance = uuid4()
            async with worker.begin() as session:
                epochs = await session.scalar(text("SELECT public.koinon_folder_publication_epochs()"))
                probe = await reserve_probe(session, route)
                original = OriginalIdentity(
                    probe.operation_id, "installation/retention-check-v1", 5, "c" * 64
                )
                ref = RetainedVersion(original, "https://fixture.example", "bucket", "key", "v")
                await bind_probe(session, route, probe.operation_id, ref, created_now=True)
                heartbeat = dict(
                    route=route,
                    routing=routing,
                    processors=processors,
                    epochs=epochs,
                    logins={
                        "document": urls["KOINON_CANON_DATABASE_URL"].username,
                        "dataset": urls["KOINON_STRUCTURED_DATABASE_URL"].username,
                    },
                )
                await record_observation(session, instance, **heartbeat)
            yield SimpleNamespace(
                heartbeat=heartbeat,
                api=api,
                worker=worker,
                roles=urls,
                admin=admin,
                owner=owner,
                instance=instance,
                login=worker_url.username,
                requirements=requirements,
            )
        finally:
            await api.dispose()
            await worker.dispose()


async def test_identical_healthy_heartbeat_renews_the_observed_worker(installed_readiness):
    from sqlalchemy.exc import IntegrityError

    from koinon.integrations.content_sources.folder_readiness_repository import (
        latest_status,
        record_observation,
    )

    value = installed_readiness
    times = text(
        "SELECT observed_at,expires_at FROM koinon_folder_worker_readiness WHERE instance_id=:instance"
    )
    async with value.api.connect() as session:
        _, observed = await latest_status(session, value.requirements, value.login)
        before = (await session.execute(times, {"instance": value.instance})).one()
    assert observed.available
    async with value.worker.begin() as session:
        await record_observation(session, value.instance, **value.heartbeat)
    async with value.api.connect() as session:
        _, renewed = await latest_status(session, value.requirements, value.login, observed.observation_id)
        after = (await session.execute(times, {"instance": value.instance})).one()
    assert renewed == observed
    assert after.observed_at > before.observed_at and after.expires_at > before.expires_at

    with value.admin.transaction():
        value.admin.execute("ALTER TABLE koinon_folder_retention_probes DISABLE TRIGGER guard_folder_probe")
        value.admin.execute(
            "UPDATE koinon_folder_retention_probes SET verified_at=clock_timestamp()-interval '91 seconds' "
            "WHERE route_sha256=%s",
            (value.heartbeat["route"],),
        )
        value.admin.execute("ALTER TABLE koinon_folder_retention_probes ENABLE TRIGGER guard_folder_probe")
    async with value.worker.begin() as session:
        with pytest.raises(IntegrityError, match="Retained probe has no fresh read verification") as rejected:
            await record_observation(session, value.instance, **value.heartbeat)
        assert rejected.value.orig.sqlstate == "23514"


async def test_changed_or_removed_worker_evidence_cannot_revive_an_observation(installed_readiness):
    from dataclasses import replace

    from koinon.integrations.content_sources.folder_readiness_repository import (
        bind_probe,
        record_observation,
        reserve_probe,
    )

    value = installed_readiness
    identity = text("SELECT observation_id FROM koinon_folder_worker_readiness WHERE instance_id=:instance")
    params = {"instance": value.instance}
    other_route = "f" * 64
    async with value.worker.begin() as session:
        current = await session.scalar(identity, params)
        original = (await reserve_probe(session, value.heartbeat["route"])).reference
        other_probe = await reserve_probe(session, other_route)
        other_ref = replace(
            original, original=replace(original.original, operation_id=other_probe.operation_id)
        )
        await bind_probe(session, other_route, other_probe.operation_id, other_ref, created_now=True)

    changes = (
        {"route": other_route},
        {"routing": "0" * 64},
        {"processors": {"document": "d" * 64}},
        {"epochs": {**value.heartbeat["epochs"], "document": str(uuid4())}},
        {"logins": {**value.heartbeat["logins"], "document": "changed_writer"}},
        {"worker_projection": {"route_revision": 1, "collection_incarnation": "collection"}},
        {"reason": "retention_unavailable"},
    )
    for change in changes:
        async with value.worker.begin() as session:
            await record_observation(session, value.instance, **(value.heartbeat | change))
            changed = await session.scalar(identity, params)
            await record_observation(session, value.instance, **value.heartbeat)
            restored = await session.scalar(identity, params)
        assert len({current, changed, restored}) == 3, change.keys()
        current = restored

    # Changing the authenticated writer also changes the evidence, even if it supplies the old login and ID.
    different_login = value.admin.execute(
        "UPDATE koinon_folder_worker_readiness SET worker_login=%s, observation_id=%s "
        "WHERE instance_id=%s RETURNING observation_id",
        (value.login, current, value.instance),
    ).fetchone()[0]
    async with value.worker.begin() as session:
        await record_observation(session, value.instance, **value.heartbeat)
        restored = await session.scalar(identity, params)
        assert len({current, different_login, restored}) == 3
        await session.execute(
            text("DELETE FROM koinon_folder_worker_readiness WHERE instance_id=:instance"), params
        )
        await record_observation(session, value.instance, **value.heartbeat)
        recreated = await session.scalar(identity, params)
        assert recreated != restored
        await record_observation(session, value.instance, **value.heartbeat)
        assert await session.scalar(identity, params) == recreated


async def test_catalog_reader_cannot_inspect_object_reference_or_write_worker_state(installed_readiness):
    from sqlalchemy.exc import DBAPIError

    value = installed_readiness
    for statement in (
        "SELECT * FROM public.koinon_folder_retention_probes",
        "INSERT INTO public.koinon_folder_worker_readiness(instance_id,reason) "
        "VALUES(gen_random_uuid(),'worker_unavailable')",
    ):
        async with value.api.connect() as session:
            with pytest.raises(DBAPIError) as denied:
                await session.execute(text(statement))
        assert denied.value.orig.sqlstate == "42501"


@pytest.mark.parametrize("change", ["vector_trigger", "clock_permission"])
async def test_native_drift_only_invalidates_affected_modes(installed_readiness, change):
    from psycopg import sql

    from koinon.integrations.content_sources.folder_execution_readiness import FolderExecutionRequirements
    from koinon.integrations.content_sources.folder_readiness_repository import latest_status

    value = installed_readiness
    async with value.api.connect() as session:
        _, positive = await latest_status(session, value.requirements, value.login)
        assert positive.available and positive.observation_id
    if change == "vector_trigger":
        value.admin.execute("ALTER TABLE public.canon_chunk_vectors DISABLE TRIGGER track_vectors_insert")
    else:
        value.admin.execute(
            sql.SQL("REVOKE UPDATE (revision) ON canon_revision.vector_scopes FROM {}").format(
                sql.Identifier(value.owner)
            )
        )
    async with value.api.connect() as session:
        _, changed = await latest_status(session, value.requirements, value.login, positive.observation_id)
        assert not changed.available and changed.reason == "native_publication_unavailable"
        dataset = FolderExecutionRequirements(
            value.requirements.routing_revision, (("dataset", "e" * 64),), ("dataset",)
        )
        assert (await latest_status(session, dataset, value.login))[1].available


@pytest.fixture
async def readiness_port(installed_readiness):
    from pyfly.context import ApplicationContext
    from pyfly.core import Config

    from koinon.integrations.content_sources.folder_readiness_repository import SqlFolderExecutionReadiness
    from koinon.integrations.content_sources.read_repository import SourceReadRepository

    value = installed_readiness
    api = value.roles["KOINON_DATABASE_URL"].set(drivername="postgresql+asyncpg")
    config = Config(
        {
            "pyfly": {
                "banner": {"mode": "off"},
                "eda": {"provider": "memory"},
                "data": {
                    "relational": {
                        "enabled": True,
                        "ddl-auto": "none",
                        "url": api.render_as_string(hide_password=False),
                    }
                },
            },
            "koinon": {"answers": {"release_proofs": {"publisher_role": value.login}}},
        }
    )
    context = ApplicationContext(config)
    context.register_bean(SourceReadRepository)
    context.register_bean(SqlFolderExecutionReadiness)
    try:
        await context.start()
        yield context.get_bean(SqlFolderExecutionReadiness)
    finally:
        await context.stop()


async def test_activation_holds_exact_observation_and_policy_until_commit(
    installed_readiness, readiness_port
):
    import psycopg

    from koinon.integrations.content_sources.folder_readiness_repository import record_observation
    from koinon.security.authority import primary_authority

    value = installed_readiness
    port = readiness_port
    observed = await port.inspect(value.requirements)
    assert observed.available
    assert not (await port.hold(value.requirements, observed.observation_id)).available
    async with primary_authority(read_only=False):
        assert await port.hold(value.requirements, observed.observation_id) == observed
        # The operator cannot change the native epoch while the activation transaction holds its claim.
        with pytest.raises(psycopg.errors.LockNotAvailable):
            value.admin.execute("SELECT canon_revision.enforce_writers(false)")
        assert not value.admin.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,7521))", (str(value.instance),)
        ).fetchone()[0]
    async with primary_authority(read_only=False) as stale:
        await stale.resource.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        assert await port.inspect(value.requirements) == observed
        async with value.worker.begin() as session:
            await record_observation(session, value.instance, reason="retention_unavailable")
        assert not (await port.hold(value.requirements, observed.observation_id)).available
    async with primary_authority(read_only=False):
        assert not (await port.hold(value.requirements, observed.observation_id)).available
    assert (await port.inspect(value.requirements)).reason == "retention_unavailable"


@pytest.mark.parametrize("healthy", [True, False])
async def test_admission_rechecks_the_heartbeat_that_held_the_worker_lock(
    installed_readiness, readiness_port, healthy
):
    import asyncio

    from koinon.integrations.content_sources.folder_readiness_repository import record_observation
    from koinon.security.authority import primary_authority

    value = installed_readiness
    observed = await readiness_port.inspect(value.requirements)
    assert observed.available

    async def admit():
        async with primary_authority(read_only=False) as unit:
            original_timeout = await unit.resource.scalar(text("SHOW lock_timeout"))
            result = await readiness_port.hold(value.requirements, observed.observation_id)
            assert await unit.resource.scalar(text("SHOW lock_timeout")) == original_timeout
            return result

    async with value.worker.begin() as writer:
        evidence = value.heartbeat if healthy else {"reason": "retention_unavailable"}
        await record_observation(writer, value.instance, **evidence)
        writer_pid = await writer.scalar(text("SELECT pg_backend_pid()"))
        admission = asyncio.create_task(admit())
        # Release the writer when the API has actually reached the advisory lock.
        waiting = False
        async with asyncio.timeout(8):
            while not admission.done():
                waiting = value.admin.execute(
                    "SELECT EXISTS (SELECT FROM pg_stat_activity WHERE %s=ANY(pg_blocking_pids(pid)))",
                    (writer_pid,),
                ).fetchone()[0]
                if waiting:
                    break
                await asyncio.sleep(0)
    result = await admission
    assert waiting, "The API must wait for the heartbeat transaction before deciding"
    if healthy:
        assert result == observed
    else:
        assert not result.available
        assert (await readiness_port.inspect(value.requirements)).reason == "retention_unavailable"


@pytest.mark.parametrize("timeout", ["80ms", "0"])
async def test_admission_bounds_worker_lock_waits(installed_readiness, readiness_port, timeout):
    import asyncio

    from koinon.integrations.content_sources.folder_readiness_repository import record_observation
    from koinon.security.authority import primary_authority

    value = installed_readiness
    observed = await readiness_port.inspect(value.requirements)
    async with value.worker.begin() as writer:
        await record_observation(writer, value.instance, **value.heartbeat)
        async with primary_authority(read_only=False) as unit:
            await unit.resource.execute(
                text("SELECT set_config('lock_timeout',:timeout,true)"), {"timeout": timeout}
            )
            if timeout == "80ms":
                # Ignoring this smaller lock timeout would raise a statement cancellation instead.
                await unit.resource.execute(text("SET LOCAL statement_timeout='300ms'"))
            started = asyncio.get_running_loop().time()
            async with asyncio.timeout(2):
                result = await readiness_port.hold(value.requirements, observed.observation_id)
            assert result.reason == "worker_unavailable"
            assert asyncio.get_running_loop().time() - started >= (0.07 if timeout == "80ms" else 0.45)
            assert await unit.resource.scalar(text("SHOW lock_timeout")) == timeout


async def test_database_expiry_invalidates_an_otherwise_healthy_observation(installed_readiness):
    from koinon.integrations.content_sources.folder_readiness_repository import (
        latest_status,
        record_observation,
    )

    value = installed_readiness
    async with value.api.connect() as session:
        _, before = await latest_status(session, value.requirements, value.login)
        assert before.available
    # Age this disposable observation without waiting for 90 seconds of wall time.
    with value.admin.transaction():
        value.admin.execute(
            "ALTER TABLE public.koinon_folder_worker_readiness DISABLE TRIGGER stamp_folder_readiness"
        )
        value.admin.execute(
            "UPDATE public.koinon_folder_worker_readiness "
            "SET expires_at=clock_timestamp()-interval '1 second' WHERE instance_id=%s",
            (value.instance,),
        )
        value.admin.execute(
            "ALTER TABLE public.koinon_folder_worker_readiness ENABLE TRIGGER stamp_folder_readiness"
        )
    async with value.api.connect() as session:
        status = (await latest_status(session, value.requirements, value.login))[1]
        assert not status.available and status.reason == "worker_unavailable"
    async with value.worker.begin() as session:
        await record_observation(session, value.instance, **value.heartbeat)
    async with value.api.connect() as session:
        _, after = await latest_status(session, value.requirements, value.login)
        assert after.available and after.observation_id != before.observation_id
        _, expired = await latest_status(session, value.requirements, value.login, before.observation_id)
        assert not expired.available

    async with value.worker.begin() as session:
        await record_observation(session, value.instance, **value.heartbeat)
    async with value.api.connect() as session:
        assert (await latest_status(session, value.requirements, value.login, after.observation_id))[
            1
        ] == after


async def test_missing_and_negative_workers_explain_why_activation_is_unavailable(
    source_sessions, source_database
):
    import psycopg
    from test_source_migration_postgres import load

    from koinon.integrations.content_sources.folder_execution_readiness import FolderExecutionRequirements
    from koinon.integrations.content_sources.folder_readiness_repository import (
        latest_status,
        record_observation,
    )

    sessions, uri = source_sessions
    _, worker, _ = source_database
    with psycopg.connect(uri) as admin:
        load("deploy/provision_roles.py").grant_folder_execution_role(admin, worker, worker=True)
    required = FolderExecutionRequirements("a" * 64, (("document", "b" * 64),), ("document",))
    async with sessions.begin() as session:
        assert (await latest_status(session, required, worker))[1].reason == "worker_unavailable"
        await record_observation(session, uuid4(), reason="retention_unavailable")
        assert (await latest_status(session, required, worker))[1].reason == "retention_unavailable"


async def test_native_challenge_requires_the_actual_database_and_dimension_writer_grant(installed_readiness):
    import secrets

    from psycopg import sql
    from sqlalchemy.ext.asyncio import create_async_engine

    from koinon.integrations.content_sources.database_topology import native_login

    value = installed_readiness
    url = value.roles["KOINON_CANON_DATABASE_URL"]
    native = create_async_engine(url.set(drivername="postgresql+asyncpg"))
    key = secrets.randbits(63) - (1 << 63)
    try:
        async with value.worker.begin() as primary, native.begin() as canon:
            pid = await primary.scalar(text("SELECT pg_backend_pid()"))
            assert await native_login(canon, pid, key, "document") is None
            await primary.execute(text("SELECT pg_advisory_xact_lock(CAST(:key AS bigint))"), {"key": key})
            assert await native_login(canon, pid, key, "document") == url.username
            assert await native_login(canon, pid, key, "dataset") is None
            # An accidental native-claim grant must not make the primary worker its own native witness.
            value.admin.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION canon_claim_source_writes(text,text,text[]) TO {}").format(
                    sql.Identifier(value.login)
                )
            )
            async with value.worker.connect() as other_primary:
                assert await native_login(other_primary, pid, key, "document") is None
    finally:
        await native.dispose()
