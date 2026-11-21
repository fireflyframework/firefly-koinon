# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Pinned original receipts through the actual migrated PostgreSQL bulk lifecycle."""

import importlib.util
import json
from hashlib import sha256
from pathlib import Path

import psycopg
import pytest
from alembic import command
from psycopg import sql
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.transaction import infrastructure_unit
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from test_bulk_native import bulk as bulk
from test_bulk_native import bulk_runtime, request
from test_bulk_pinned_migration import invalid_references
from test_bulk_writer_leases import expire_writer

from koinon.communications.recovery_entities import WelcomeRecoveryRecord
from koinon.knowledge.bulk.dtos import BulkAction
from koinon.knowledge.bulk.repositories import BulkRepository
from koinon.knowledge.bulk.service import FileBatches
from tests.integrations.content_sources.retained_reader_fixture import single_item_batch
from tests.private_postgres_socket import owned_bulk_database, owned_bulk_role

pytestmark = pytest.mark.integration


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def bulk_schema_migrated():
    return True


def migrate_bulk_database(url, revision="heads"):
    root = Path(__file__).resolve().parents[4]
    migrate = load(root / "deploy/migrate.py", "pinned_bulk_migrate")
    engine = create_engine(url.set(drivername="postgresql+psycopg"))
    try:
        with engine.connect() as connection:
            config = migrate.history_config("native", root / "deploy/migrations/native_versions", connection)
            command.upgrade(config, revision)
            connection.commit()
    finally:
        engine.dispose()


@pytest.fixture
def bulk_url(request):
    with owned_bulk_database("pinned_bulk_") as url:
        migrate_bulk_database(url, getattr(request, "param", "heads"))
        yield url.render_as_string(hide_password=False)


async def original(bulk, tmp_path, content=b"original"):
    batch = await bulk.service.create("issuer|editor", "north", request(bulk.target, content), "create")
    item = (await bulk.service.items("issuer|editor", "north", batch.id)).items[0]
    ticket = await bulk.service.reserve_stream("issuer|editor", "north", batch.id, item.id, "upload")
    path = tmp_path / "original"
    path.write_bytes(content)
    return batch, item, ticket, path


async def saved(bulk, ticket):
    registry = bulk.context.get_bean(DataSourceRegistry)
    async with infrastructure_unit(registry.get("primary")):
        records = bulk.context.get_bean(BulkRepository)
        upload = await records.upload_by_id(ticket.upload_id)
        assert upload.object_reference_json["sha256"] == ticket.sha256
        assert upload.status == "verified" and not upload.permit_held
        assert (await records.quota("global:uploads")).active_uploads == 0
        assert (await records.quota("tenant:north")).reserved_bytes == ticket.size_bytes
        return dict(upload.object_reference_json)


async def test_migrated_postgres_finishes_pinned_file_and_replays_exact_receipt(bulk, tmp_path):
    batch, item, ticket, path = await original(bulk, tmp_path)
    receipt = await bulk.service.finish_stream(
        "issuer|editor", "north", batch.id, item.id, ticket, path, 8, ticket.sha256
    )
    reference = await saved(bulk, ticket)
    replay = await bulk.service.reserve_stream("issuer|editor", "north", batch.id, item.id, "upload")
    again = await bulk.service.finish_stream(
        "issuer|editor", "north", batch.id, item.id, replay, None, 8, ticket.sha256
    )
    assert again == receipt and await saved(bulk, ticket) == reference
    assert (await bulk.service.get("issuer|editor", "north", batch.id)).counts == {"staged": 1}


async def test_migrated_postgres_recovers_retained_pinned_file_without_another_upload(bulk, tmp_path):
    batch, item, ticket, path = await original(bulk, tmp_path, b"x" * (32 * 1024**2 + 1))
    reference = await bulk.service.storage.put_file(ticket.object_key, path, ticket.sha256)
    await expire_writer(bulk, ticket.upload_id)
    await bulk.service.abort_stream("north", ticket)
    current = await bulk.service.recover_original(
        "issuer|editor",
        "north",
        batch.id,
        item.id,
        BulkAction(expected_revision=batch.revision),
        "recover",
    )
    assert current.counts == {"staged": 1}
    assert await saved(bulk, ticket) == reference.to_dict()
    async with infrastructure_unit(bulk.context.get_bean(DataSourceRegistry).get("primary")):
        assert await bulk.context.get_bean(BulkRepository).upload_count(item.id) == 1


async def test_migrated_postgres_pinned_reference_cannot_change_or_disappear(bulk, tmp_path, bulk_url):
    batch, item, ticket, path = await original(bulk, tmp_path)
    await bulk.service.finish_stream(
        "issuer|editor", "north", batch.id, item.id, ticket, path, 8, ticket.sha256
    )
    reference = await saved(bulk, ticket)
    uri = make_url(bulk_url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(uri, autocommit=True) as connection:
        connection.execute(
            "UPDATE koinon_bulk_uploads SET object_reference_json=%s WHERE id=%s",
            (json.dumps(dict(reversed(list(reference.items())))), ticket.upload_id),
        )
        for field, value in [
            ("version", "another"),
            ("sha256", "f" * 64),
            ("key", "another"),
            ("size_bytes", 8.0),
            ("schema_version", 1.0),
        ]:
            with pytest.raises(psycopg.Error, match="Immutable bulk"):
                connection.execute(
                    "UPDATE koinon_bulk_uploads SET object_reference_json=%s WHERE id=%s",
                    (json.dumps({**reference, field: value}), ticket.upload_id),
                )
        for value in (None, "null"):
            with pytest.raises(psycopg.Error, match="Immutable bulk"):
                connection.execute(
                    "UPDATE koinon_bulk_uploads SET object_reference_json=%s WHERE id=%s",
                    (value, ticket.upload_id),
                )
        for assignment in ("object_key='other'", "permit_held=true", "status='uploading'"):
            with pytest.raises(psycopg.Error, match="Immutable bulk"):
                connection.execute(
                    "UPDATE koinon_bulk_uploads SET " + assignment + " WHERE id=%s", (ticket.upload_id,)
                )
        with pytest.raises(psycopg.Error, match="Retain bulk"):
            connection.execute("DELETE FROM koinon_bulk_uploads WHERE id=%s", (ticket.upload_id,))
    assert await saved(bulk, ticket) == reference


async def test_migrated_postgres_validates_first_pin_against_public_manifest_as_runtime(
    bulk, tmp_path, bulk_url, request
):
    _, item, ticket, path = await original(bulk, tmp_path)
    reference = (await bulk.service.storage.put_file(ticket.object_key, path, ticket.sha256)).to_dict()
    uri = make_url(bulk_url).set(drivername="postgresql").render_as_string(hide_password=False)
    role = owned_bulk_role(request, uri, "pinned_runtime_")
    with psycopg.connect(uri, autocommit=True) as connection:
        connection.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role)))
        connection.execute(
            sql.SQL("GRANT SELECT ON public.koinon_bulk_items TO {}").format(sql.Identifier(role))
        )
        connection.execute(
            sql.SQL("GRANT SELECT,INSERT,UPDATE ON public.koinon_bulk_uploads TO {}").format(
                sql.Identifier(role)
            )
        )
        function = connection.execute(
            "SELECT prosecdef,proconfig FROM pg_proc "
            "WHERE oid='public.koinon_bulk_uploads_guard()'::regprocedure"
        ).fetchone()
        assert function == (False, ["search_path=pg_catalog"])
        connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        connection.execute("CREATE TEMP TABLE koinon_bulk_items(id TEXT,sha256 TEXT,size_bytes BIGINT)")
        connection.execute("INSERT INTO pg_temp.koinon_bulk_items VALUES (%s,%s,9)", (item.id, "c" * 64))
        connection.execute("SET search_path=pg_temp,public")
        with pytest.raises(psycopg.Error, match="Invalid bulk pinned receipt"):
            connection.execute(
                "UPDATE public.koinon_bulk_uploads SET object_reference_json=%s WHERE id=%s",
                (json.dumps({**reference, "sha256": "c" * 64, "size_bytes": 9}), ticket.upload_id),
            )
        for raw in (
            json.dumps(reference).replace('"size_bytes": 8', '"size_bytes": 8e0'),
            json.dumps(reference).replace('"schema_version": 1', '"schema_version": 1e0'),
        ):
            with pytest.raises(psycopg.Error, match="Invalid bulk pinned receipt"):
                connection.execute(
                    "UPDATE public.koinon_bulk_uploads SET object_reference_json=%s WHERE id=%s",
                    (raw, ticket.upload_id),
                )
        for invalid in invalid_references(reference):
            with pytest.raises(psycopg.Error, match="Invalid bulk pinned receipt"):
                connection.execute(
                    "UPDATE public.koinon_bulk_uploads SET object_reference_json=%s WHERE id=%s",
                    (json.dumps(invalid), ticket.upload_id),
                )
        connection.execute(
            "UPDATE public.koinon_bulk_uploads SET object_reference_json='null' WHERE id=%s",
            (ticket.upload_id,),
        )
        connection.execute(
            "UPDATE public.koinon_bulk_uploads SET object_reference_json=%s WHERE id=%s",
            (json.dumps(reference), ticket.upload_id),
        )
        with pytest.raises(psycopg.Error, match="Immutable bulk pinned receipt"):
            connection.execute(
                "UPDATE public.koinon_bulk_uploads SET object_reference_json=NULL WHERE id=%s",
                (ticket.upload_id,),
            )
        with pytest.raises(psycopg.Error, match="Invalid bulk pinned receipt"):
            connection.execute(
                "INSERT INTO public.koinon_bulk_uploads "
                "(id,item_id,key_hash,object_key,status,permit_held,created_at,object_reference_json) "
                "VALUES ('forged',%s,'forged','unmatched','verified',false,CURRENT_TIMESTAMP,%s)",
                (item.id, json.dumps(reference)),
            )


def seed_historical_upload(connection, size, digest, key, storage_identity):
    connection.execute("INSERT INTO lattice_tenants VALUES ('north','North',now())")
    connection.execute(
        "INSERT INTO lattice_memberships(id,subject,tenant_id,role,active,created_at) "
        "VALUES ('editor','issuer|editor','north','editor',true,now())"
    )
    for kind, parent, workspace, project in (
        ("workspace", None, "workspace", None),
        ("project", "workspace", "workspace", "project"),
        ("collection", "project", "workspace", "project"),
        ("source", "collection", "workspace", "project"),
        ("document", "source", "workspace", "project"),
    ):
        connection.execute(
            "INSERT INTO lattice_catalog(id,tenant_id,workspace_id,project_id,parent_id,kind,name,"
            "description,status,metadata_json,created_by,created_at,updated_at,updated_by) "
            "VALUES (%s,'north',%s,%s,%s,%s,%s,'','ready',%s,'issuer|editor',now(),now(),'issuer|editor')",
            (kind, workspace, project, parent, kind, kind, json.dumps({"sha256": digest})),
        )
    batch = single_item_batch(
        "batch",
        "issuer|editor",
        client_item_id="client",
        filename="facts.md",
        mode="document",
        size_bytes=size,
        sha256=digest,
        destination=("workspace", "project", "collection"),
    )
    connection.execute(
        "INSERT INTO koinon_bulk_batches(id,tenant_id,subject,workspace_id,project_id,parent_id,key_hash,"
        "request_hash,request_json,actions_json,revision,submitted,cancelled,total_bytes,"
        "created_at,expires_at) "
        "VALUES ('batch','north','issuer|editor','workspace','project','collection',%s,%s,"
        "%s,'{}',1,false,false,%s,now(),now()+interval '1 day')",
        (batch["key_hash"], batch["request_hash"], json.dumps(batch["request_json"]), size),
    )
    connection.execute(
        "INSERT INTO koinon_bulk_items(id,batch_id,ordinal,client_item_id,filename,mode,size_bytes,sha256,"
        "source_id,asset_id,status,connection_json) VALUES ('item','batch',0,'client','facts.md','document',"
        "%s,%s,'source','document','awaiting_upload','{}')",
        (size, digest),
    )
    connection.execute(
        "INSERT INTO koinon_bulk_quotas VALUES ('tenant:north',%s,1),('global:uploads',0,1)", (size,)
    )
    connection.execute(
        "INSERT INTO koinon_bulk_uploads(id,item_id,key_hash,object_key,status,permit_held,created_at) "
        "VALUES ('upload','item','upload-key',%s,'uploading',true,now()-interval '2 days')",
        (key,),
    )
    connection.execute(
        "INSERT INTO koinon_bulk_upload_states(upload_id,generation,owner_hash,operation,"
        "lease_until,storage_identity) "
        "VALUES ('upload',1,%s,'writing',now()-interval '1 hour',%s)",
        ("a" * 64, storage_identity),
    )


@pytest.mark.parametrize("bulk_url", ["koinon_0039_answer_release"], indirect=True)
async def test_upgrade_retains_failed_original_then_explicit_recovery_pins_once(tmp_path, bulk_url):
    target = make_url(bulk_url)
    uri = target.set(drivername="postgresql").render_as_string(hide_password=False)
    key = "bulk/batch/item/upload.blob"
    original_file = tmp_path / "original"
    content = b"x" * (32 * 1024**2 + 1)
    original_file.write_bytes(content)
    digest = sha256(content).hexdigest()
    with psycopg.connect(uri) as connection:
        assert connection.execute("SELECT version_num FROM koinon_native_version").fetchone() == (
            "koinon_0039_answer_release",
        )
        assert connection.execute(
            "SELECT to_regclass(%s)", (f"public.{WelcomeRecoveryRecord.__tablename__}",)
        ).fetchone() == (None,)
    async with bulk_runtime(tmp_path, bulk_url, schema_migrated=True) as context:
        service = context.get_bean(FileBatches)
        with psycopg.connect(uri) as connection:
            seed_historical_upload(connection, len(content), digest, key, service.storage.identity())
        reference = await service.storage.put_file(key, original_file, digest)
        with psycopg.connect(uri) as connection:
            with (
                pytest.raises(psycopg.errors.RaiseException, match="Immutable bulk identity or receipt"),
                connection.transaction(),
            ):
                connection.execute(
                    "UPDATE koinon_bulk_uploads SET object_reference_json=%s, status='verified', "
                    "permit_held=false WHERE id='upload'",
                    (json.dumps(reference.to_dict()),),
                )
            before = connection.execute("SELECT to_jsonb(u) FROM koinon_bulk_uploads u").fetchall()
        engine = create_engine(target.set(drivername="postgresql+psycopg"))
        root = Path(__file__).resolve().parents[4]
        migrate = load(root / "deploy/migrate.py", "pinned_upgrade_migrate")
        try:
            with engine.connect() as connection:
                config = migrate.history_config(
                    "native", root / "deploy/migrations/native_versions", connection
                )
                command.upgrade(config, "heads")
                connection.commit()
                assert (
                    connection.exec_driver_sql("SELECT to_jsonb(u) FROM koinon_bulk_uploads u").all()
                    == before
                )
        finally:
            engine.dispose()
        action = BulkAction(expected_revision=1)
        for _ in range(2):
            current = await service.recover_original(
                "issuer|editor", "north", "batch", "item", action, "recover-original"
            )
            assert current.counts == {"staged": 1}
        with psycopg.connect(uri) as connection:
            assert connection.execute(
                "SELECT object_reference_json,status,permit_held FROM koinon_bulk_uploads"
            ).fetchall() == [(reference.to_dict(), "verified", False)]
            assert connection.execute("SELECT count(*) FROM koinon_bulk_recoveries").fetchone() == (1,)


async def test_busy_catalog_admission_rolls_back_and_accepts_the_same_key_after_release(bulk, bulk_url):
    from pyfly.kernel import ServiceUnavailableException

    manifest = request(bulk.target)
    uri = make_url(bulk_url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(uri) as holder:
        holder.execute("SELECT revision FROM koinon_release_integrity_revision WHERE id=1 FOR UPDATE")
        with pytest.raises(ServiceUnavailableException) as busy:
            await bulk.service.create("issuer|editor", "north", manifest, "busy-admission")
        assert busy.value.code == "BULK_ADMISSION_BUSY"
        assert holder.execute("SELECT count(*) FROM koinon_bulk_batches").fetchone() == (0,)
    accepted = await bulk.service.create("issuer|editor", "north", manifest, "busy-admission")
    replay = await bulk.service.create("issuer|editor", "north", manifest, "busy-admission")
    assert accepted.id == replay.id
    with psycopg.connect(uri) as reader:
        assert reader.execute("SELECT count(*) FROM koinon_bulk_batches").fetchone() == (1,)
        assert reader.execute("SELECT count(*) FROM koinon_bulk_items").fetchone() == (len(manifest.items),)


async def test_public_admission_waits_its_turn_before_locking_catalog_rows(bulk, bulk_url):
    import asyncio

    uri = make_url(bulk_url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(uri) as blocker, psycopg.connect(uri, autocommit=True) as observer:
        blocker.execute("SELECT pg_advisory_xact_lock(hashtext('koinon.bulk'), hashtext('catalog-write.v1'))")
        task = asyncio.create_task(
            bulk.service.create("issuer|editor", "north", request(bulk.target), "ordered-admission")
        )
        try:
            async with asyncio.timeout(5):
                while not observer.execute(
                    "SELECT EXISTS(SELECT FROM pg_locks WHERE locktype='advisory' AND NOT granted "
                    "AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) "
                    "AND classid=hashtext('koinon.bulk')::oid AND objid=hashtext('catalog-write.v1')::oid "
                    "AND objsubid=2)"
                ).fetchone()[0]:
                    assert not task.done(), "Admission bypassed the catalog writer queue"
                    await asyncio.sleep(0)
            # The queued admission leaves the authority rows available to other operations.
            observer.execute(
                "SELECT id FROM lattice_catalog WHERE id=%s FOR UPDATE NOWAIT", (bulk.target["parent_id"],)
            )
        finally:
            blocker.rollback()
            batch = await task
    assert (await bulk.service.get("issuer|editor", "north", batch.id)).id == batch.id


async def test_catalog_write_wait_preserves_operator_timeout_and_rolls_back_on_contention(bulk, bulk_url):
    from sqlalchemy.exc import DBAPIError

    manager = bulk.context.get_bean(DataSourceRegistry).get("primary")
    records = bulk.context.get_bean(BulkRepository)
    uri = make_url(bulk_url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(uri) as blocker:
        blocker.execute("SELECT pg_advisory_xact_lock(hashtext('koinon.bulk'), hashtext('catalog-write.v1'))")
        with pytest.raises(DBAPIError) as busy:
            async with infrastructure_unit(manager):
                session = records._require_session()
                await session.execute(text("SET LOCAL lock_timeout='35ms'"))
                await session.execute(text("SET LOCAL statement_timeout='1s'"))
                await records.order_catalog_write()
        assert busy.value.orig.sqlstate == "55P03"
    async with infrastructure_unit(manager):
        session = records._require_session()
        await session.execute(text("SET LOCAL lock_timeout='7s'"))
        await records.order_catalog_write()
        assert await session.scalar(text("SHOW lock_timeout")) == "7s"


async def test_existing_write_unit_preserves_its_catalog_lock_order(bulk, bulk_url):
    manager = bulk.context.get_bean(DataSourceRegistry).get("primary")
    uri = make_url(bulk_url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(uri) as blocker:
        blocker.execute("SELECT pg_advisory_xact_lock(hashtext('koinon.bulk'), hashtext('catalog-write.v1'))")
        async with infrastructure_unit(manager):
            records = bulk.context.get_bean(BulkRepository)
            await records._require_session().execute(text("SET LOCAL lock_timeout='100ms'"))
            batch = await bulk.service.create(
                "issuer|editor", "north", request(bulk.target), "joined-admission"
            )
    assert (await bulk.service.get("issuer|editor", "north", batch.id)).id == batch.id
