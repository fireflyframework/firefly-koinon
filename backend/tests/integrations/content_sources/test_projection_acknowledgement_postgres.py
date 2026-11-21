# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A folder receipt must hold the current Chroma generation in its primary transaction."""

import psycopg
import pytest
from pyfly.kernel import ConflictException
from test_acknowledgement_postgres import (
    empty_listing as empty_listing,
)
from test_acknowledgement_postgres import (
    lifecycle as lifecycle,
)
from test_acknowledgement_postgres import (
    mixed_intake as mixed_intake,
)
from test_acknowledgement_postgres import (
    producer as producer,
)
from test_acknowledgement_postgres import (
    real_document_receipt as real_document_receipt,
)
from test_acknowledgement_postgres import (
    review as review,
)
from test_acknowledgement_postgres import (
    source_database as source_database,
)
from test_acknowledgement_postgres import (
    source_files as source_files,
)
from test_acknowledgement_postgres import (
    source_sessions as source_sessions,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True),
    pytest.mark.parametrize("producer", ["mixed"], indirect=True),
]


async def test_native_only_receipt_cannot_acknowledge_after_route_provisioning(
    real_document_receipt,
    source_database,
):
    current = real_document_receipt
    uri = source_database[0].set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(uri) as operator:
        operator.execute(
            "INSERT INTO canon_revision.projection_routes VALUES (%s,%s,1,'blue',true)",
            (current.lease.tenant_id, current.receipt.native_workspace_id),
        )
    with pytest.raises(ConflictException, match="cannot be acknowledged"):
        await current.port.acknowledge(current.lease, current.receipt)
    with psycopg.connect(uri) as observer:
        assert observer.execute(
            "SELECT acknowledgement_sha256 FROM koinon_content_publication_baselines WHERE attempt_id=%s",
            (current.receipt.source_attempt_id,),
        ).fetchone() == (None,)


@pytest.fixture
async def projected_document(mixed_intake, source_database, tmp_path, monkeypatch, managed_originals):
    from types import SimpleNamespace

    from flycanon.core.projection_manifest import projection_manifest_sha256
    from flycanon.core.services.retrieval.corpus_factory import BoundSearchProjection
    from flycanon.core.services.sources.intake_service import IntakeService
    from test_folder_sync_execution_postgres import claim_native, document_native

    class Publisher:
        async def publish_generation(self, records, **identity):
            return SimpleNamespace(
                **dict(identity, manifest_sha256=projection_manifest_sha256(records)),
                record_count=len(records),
            )

    for _ in range(2):
        current = await claim_native(mixed_intake)
        if current.lease.mode == "document":
            break
    assert current.lease.mode == "document"
    port, _, _ = await document_native(current, source_database, tmp_path)
    retained = managed_originals()
    port.retained = SimpleNamespace(get=lambda: retained)
    service = port.facade().domains._resolve(IntakeService)._lineage_pipeline.components
    monkeypatch.setattr(service.settings, "search_projection", "chroma")
    monkeypatch.setattr(
        service.indexer._context, "search_projection", BoundSearchProjection(1, "blue", Publisher())
    )

    target = source_database[0]
    uri = target.set(drivername="postgresql").render_as_string(hide_password=False)
    workspace = current.lease.tenant_id, current.native_workspace
    with psycopg.connect(uri) as admin:
        admin.execute("INSERT INTO canon_revision.projection_routes VALUES (%s,%s,1,'blue',true)", workspace)
    receipt = await port.execute(current.lease, current.content)
    return current, port, receipt, uri, workspace


async def test_disabled_and_replaced_route_denies_the_committed_document(projected_document):
    current, port, receipt, uri, workspace = projected_document
    with psycopg.connect(uri) as operator:
        for change in ("enabled=false", "enabled=true,route_revision=2"):
            operator.execute(
                "UPDATE canon_revision.projection_routes SET "
                + change
                + " WHERE (tenant_id,workspace_id)=(%s,%s)",
                workspace,
            )
            operator.commit()
            with pytest.raises(ConflictException, match="cannot be acknowledged"):
                await port.acknowledge(current.lease, receipt)
            assert operator.execute(
                "SELECT acknowledgement_sha256 FROM koinon_content_publication_baselines WHERE attempt_id=%s",
                (receipt.source_attempt_id,),
            ).fetchone() == (None,)


async def test_primary_role_holds_the_exact_generation_through_commit(
    projected_document,
    source_database,
    tmp_path,
    monkeypatch,
):
    from uuid import uuid4

    from psycopg import sql
    from psycopg.types.json import Jsonb
    from pyfly.data.relational.datasource_registry import DataSourceRegistry
    from pyfly.data.transaction import current_unit_of_work
    from sqlalchemy import event
    from test_source_migration_postgres import load, process_role_urls

    current, port, receipt, uri, workspace = projected_document
    target, verifier, _ = source_database
    route = "UPDATE canon_revision.projection_routes SET enabled=false WHERE (tenant_id,workspace_id)=(%s,%s)"
    committed = []
    original = port._record_success

    def invalidate(writer, journal_target):
        writer.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(projector)))
        writer.execute(
            "SELECT set_config('app.tenant_id',%s,true),set_config('app.workspace_id',%s,true)", workspace
        )
        return writer.execute(
            "SELECT public.canon_projection_invalidate(%s)", (Jsonb(journal_target),)
        ).fetchone()[0]

    def at_commit(_):
        with psycopg.connect(uri) as writer:
            writer.execute("SET LOCAL lock_timeout='150ms'")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                writer.execute(route, workspace)
        with psycopg.connect(uri) as writer:
            writer.execute("SET LOCAL lock_timeout='150ms'")
            with pytest.raises(psycopg.errors.LockNotAvailable):
                invalidate(writer, active)
        committed.append(receipt.source_attempt_id)

    async def observe(*args):
        await original(*args)
        resource = current_unit_of_work("primary").resource
        event.listen(resource.sync_session, "before_commit", at_commit, once=True)

    monkeypatch.setattr(port, "_record_success", observe)
    with process_role_urls(target, tmp_path, monkeypatch) as roles:
        primary_role = roles["KOINON_DATABASE_URL"].username
        projector = roles["KOINON_CANON_DATABASE_URL"].username
        provisioner = load("deploy/provision_roles.py")
        engine = (
            current.producer.review.context.get_bean(DataSourceRegistry).get("primary").engine.sync_engine
        )

        def restrict(connection):
            connection.exec_driver_sql(
                sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(primary_role)).as_string()
            )

        with psycopg.connect(uri) as admin:
            (active,) = admin.execute(
                "SELECT target FROM canon_revision.projection_targets WHERE (tenant_id,workspace_id)=(%s,%s) "
                "AND state='ready'",
                workspace,
            ).fetchone()
            for role in (primary_role, verifier + "_ack", projector):
                assert admin.execute(
                    "SELECT has_function_privilege(%s,'public.canon_projection_invalidate(jsonb)','EXECUTE')",
                    (role,),
                ).fetchone() == (False,)
            provisioner.provision_chroma_projection(admin, projector)
            provisioner.provision_chroma_projection(admin, projector, check=True)
            for role in (primary_role, verifier + "_ack"):
                assert admin.execute(
                    "SELECT has_column_privilege(%s,'canon_revision.projection_targets','payload','SELECT'), "
                    "has_function_privilege(%s,'public.canon_projection_lookup(text,text,text)','EXECUTE')",
                    (role, role),
                ).fetchone() == (False, False)
            ack_role = verifier + "_ack"
            provision = provisioner.provision_native_acknowledgement
            with admin.transaction(force_rollback=True):
                admin.execute(
                    sql.SQL("GRANT SELECT (payload) ON canon_revision.projection_targets TO {}").format(
                        sql.Identifier(ack_role)
                    )
                )
                with pytest.raises(RuntimeError, match="Excess native acknowledgement SELECT"):
                    provision(admin, ack_role, domains=("canon",), check=True)
            with admin.transaction(force_rollback=True):
                admin.execute(
                    sql.SQL(
                        "GRANT EXECUTE ON FUNCTION public.canon_projection_lookup(text,text,text) TO {}"
                    ).format(sql.Identifier(ack_role))
                )
                with pytest.raises(RuntimeError, match="cannot read projection replay payloads"):
                    provision(admin, ack_role, domains=("canon",), check=True)
        event.listen(engine, "begin", restrict)
        try:
            # Simulate a corrupted identity on the otherwise verified active journal row.
            with psycopg.connect(uri) as operator:
                (generation,) = operator.execute(
                    "SELECT generation_id FROM canon_revision.projection_targets "
                    "WHERE target->>'attempt_id'=%s",
                    (receipt.source_attempt_id,),
                ).fetchone()
                changed = uuid4()
                move = "UPDATE canon_revision.projection_targets SET generation_id=%s WHERE generation_id=%s"
                operator.execute(move, (changed, generation))
                operator.commit()
                with pytest.raises(ConflictException, match="cannot be acknowledged"):
                    await port.acknowledge(current.lease, receipt)
                operator.execute(move, (generation, changed))
            await port.acknowledge(current.lease, receipt)
            with psycopg.connect(uri) as writer:
                assert not invalidate(writer, dict(active, generation_id=str(uuid4())))
                assert invalidate(writer, active)
        finally:
            event.remove(engine, "begin", restrict)
    assert committed == [receipt.source_attempt_id]
    with psycopg.connect(uri) as admin:
        assert admin.execute(route, workspace).rowcount == 1
        assert admin.execute(
            "SELECT attempt_id FROM koinon_content_imported_versions WHERE attempt_id=%s",
            (receipt.source_attempt_id,),
        ).fetchone() == (receipt.source_attempt_id,)
