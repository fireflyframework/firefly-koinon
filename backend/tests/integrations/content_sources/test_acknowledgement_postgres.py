# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""The exact native revision remains locked until the primary publication commits."""

import psycopg
import pytest
from test_folder_sync_execution_postgres import (
    empty_listing as empty_listing,
)
from test_folder_sync_execution_postgres import (
    lifecycle as lifecycle,
)
from test_folder_sync_execution_postgres import (
    mixed_intake as mixed_intake,
)
from test_folder_sync_execution_postgres import (
    producer as producer,
)
from test_folder_sync_execution_postgres import (
    real_document_receipt as real_document_receipt,
)
from test_folder_sync_execution_postgres import (
    review as review,
)
from test_folder_sync_execution_postgres import (
    source_database as source_database,
)
from test_folder_sync_execution_postgres import (
    source_files as source_files,
)
from test_folder_sync_execution_postgres import (
    source_sessions as source_sessions,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True),
    pytest.mark.parametrize("producer", ["mixed"], indirect=True),
]


async def test_primary_rollback_releases_document_guard_without_acknowledging(
    real_document_receipt, source_database, monkeypatch
):
    current = real_document_receipt
    url = source_database[0].set(drivername="postgresql").render_as_string(hide_password=False)
    lock_root = """SELECT revision FROM canon_revision.source_roots
        WHERE tenant_id=%s AND workspace_id=%s AND source_id=%s FOR UPDATE NOWAIT"""
    scope = (current.lease.tenant_id, current.receipt.native_workspace_id, current.receipt.native_source_id)
    original = current.port._record_success

    class AbortCommit(Exception):
        pass

    async def interrupt(*args):
        await original(*args)
        with psycopg.connect(url) as competing, pytest.raises(psycopg.errors.LockNotAvailable):
            competing.execute(lock_root, scope)
        raise AbortCommit()

    monkeypatch.setattr(current.port, "_record_success", interrupt)
    with pytest.raises(AbortCommit):
        await current.port.acknowledge(current.lease, current.receipt)

    with psycopg.connect(url) as competing:
        assert competing.execute(lock_root, scope).fetchone() is not None
        header = competing.execute(
            "SELECT acknowledgement_sha256 FROM public.koinon_content_publication_baselines "
            "WHERE attempt_id=%s",
            (current.receipt.source_attempt_id,),
        ).fetchone()
        assert header == (None,)
    monkeypatch.setattr(current.port, "_record_success", original)
    await current.port.acknowledge(current.lease, current.receipt)
    with psycopg.connect(url) as competing:
        assert competing.execute(lock_root, scope).fetchone() is not None
        assert competing.execute(
            "SELECT attempt_id FROM public.koinon_content_imported_versions WHERE attempt_id=%s",
            (current.receipt.source_attempt_id,),
        ).fetchone() == (current.receipt.source_attempt_id,)


async def test_missing_promotion_denies_the_receipt_and_preserves_primary_rows(
    real_document_receipt, source_database, monkeypatch
):
    from pyfly.kernel import ConflictException

    current = real_document_receipt
    url = source_database[0].set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(url) as connection:
        deleted = connection.execute(
            "DELETE FROM canon_revision.promotions WHERE attempt_id=%s RETURNING version_id",
            (current.receipt.source_attempt_id,),
        ).fetchone()
        assert deleted == (current.receipt.source_version_id,)

    assert (await current.port.inspect_committed(current.lease)).receipt == current.receipt

    async def ordinary_intake_scope(*args, **kwargs):
        pytest.fail("A private source claim reached the ordinary upload recovery path")

    with monkeypatch.context() as recovery:
        recovery.setattr(current.queue.authority, "destination", ordinary_intake_scope)
        with pytest.raises(ConflictException) as generic:
            await current.port.acknowledge_committed(current.lease, current.receipt)
        assert generic.value.code == "SOURCE_PUBLICATION_DENIED"
    with pytest.raises(ConflictException, match="cannot be acknowledged"):
        await current.port.acknowledge(current.lease, current.receipt)
    with psycopg.connect(url) as connection:
        assert connection.execute(
            "SELECT acknowledgement_sha256 FROM public.koinon_content_publication_baselines "
            "WHERE attempt_id=%s",
            (current.receipt.source_attempt_id,),
        ).fetchone() == (None,)
        assert (
            connection.execute(
                "SELECT attempt_id FROM public.koinon_content_imported_versions WHERE attempt_id=%s",
                (current.receipt.source_attempt_id,),
            ).fetchone()
            is None
        )


async def test_native_writer_must_see_this_primary_transaction_in_its_database(mixed_intake, source_database):
    from types import SimpleNamespace

    from pyfly.data.relational.datasource_registry import DataSourceRegistry
    from pyfly.kernel import ConflictException

    from koinon.integrations.content_sources.acknowledgement import PostgresNativePublicationLocation
    from koinon.security.authority import primary_authority

    value = mixed_intake.producer
    registry = value.review.context.get_bean(DataSourceRegistry)
    url = source_database[0].set(drivername="postgresql+asyncpg")
    receipt = SimpleNamespace(domain="structured", native_workspace_id="workspace")
    same = registry.register("ack_same", url.render_as_string(hide_password=False))
    split = registry.register("ack_split", url.set(database="postgres").render_as_string(hide_password=False))

    def location(source):
        return PostgresNativePublicationLocation(
            value.admission, receipt, None, lambda: SimpleNamespace(native=lambda: source)
        )

    async with primary_authority(read_only=False):
        await location(same).require_shared_database()
        with pytest.raises(ConflictException, match="cannot be acknowledged"):
            await location(split).require_shared_database()

        async def unexpected_write():
            pytest.fail("An ambient caller reached the primary write")

        with pytest.raises(ConflictException, match="cannot be acknowledged"):
            await value.writer.acknowledgement_for(location(same)).acknowledge(
                value.admission, value.execution, receipt, unexpected_write
            )
    with pytest.raises(ConflictException, match="cannot be acknowledged"):
        await location(same).require_shared_database()


async def test_dataset_root_is_locked_at_primary_commit(
    mixed_intake, source_database, tmp_path, monkeypatch, managed_originals
):
    from types import SimpleNamespace

    from pyfly.data.transaction import current_unit_of_work
    from sqlalchemy import event
    from test_folder_sync_execution_postgres import claim_native, dataset_native

    for _ in range(2):
        current = await claim_native(mixed_intake)
        if current.lease.mode == "dataset":
            break
    assert current.lease.mode == "dataset"
    native, _, _ = await dataset_native(current, source_database, tmp_path, monkeypatch)
    native.retained = SimpleNamespace(get=managed_originals)
    receipt = await native.execute(current.lease, current.content)
    url = source_database[0].set(drivername="postgresql").render_as_string(hide_password=False)
    root = """SELECT revision FROM structured_revision.dataset_roots
        WHERE tenant_id=%s AND workspace_id=%s AND dataset_id=%s FOR UPDATE NOWAIT"""
    scope = current.lease.tenant_id, receipt.native_workspace_id, receipt.native_asset_id
    imported = "SELECT attempt_id FROM koinon_content_imported_versions WHERE attempt_id=%s"
    committed = []

    def before_commit(_):
        with psycopg.connect(url) as competitor:
            assert competitor.execute(imported, (receipt.source_attempt_id,)).fetchone() is None
            with pytest.raises(psycopg.errors.LockNotAvailable):
                competitor.execute(root, scope)
            committed.append(receipt.source_attempt_id)

    original = native._record_success

    async def observe_commit(*args):
        await original(*args)
        session = current_unit_of_work("primary").resource
        event.listen(session.sync_session, "before_commit", before_commit, once=True)

    monkeypatch.setattr(native, "_record_success", observe_commit)
    await native.acknowledge(current.lease, receipt)
    assert committed == [receipt.source_attempt_id]
    with psycopg.connect(url) as competitor:
        assert competitor.execute(root, scope).fetchone() is not None
        assert competitor.execute(imported, (receipt.source_attempt_id,)).fetchone() == (
            receipt.source_attempt_id,
        )
