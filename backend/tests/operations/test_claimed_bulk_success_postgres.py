# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Recover genuine native commits through both production claimed-item entrypoints."""

import asyncio
import runpy
import sys
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.kernel import ConflictException
from sqlalchemy.engine import make_url
from test_answer_proof_process import claimed_login_database as claimed_login_database
from test_role_composition import config

from koinon.app import create_application
from koinon.assistants.entities import Provider
from koinon.assistants.repositories import ProviderRepository
from koinon.catalog.entities import Membership, Tenant
from koinon.catalog.repositories import MembershipRepository, TenantRepository
from koinon.catalog.service import CatalogService
from koinon.knowledge.adapters import native_scope
from koinon.knowledge.bulk.dtos import BulkAction, BulkRecoveryAction, FileBatchCreate
from koinon.knowledge.bulk.queue import BulkQueue
from koinon.knowledge.bulk.service import FileBatches
from koinon.knowledge.bulk.worker import claimed_child_environment
from koinon.knowledge.bulk_queries.dtos import BatchQueryOutcome, QueryBatchCreate
from koinon.knowledge.bulk_queries.native import BulkQueryNative
from koinon.knowledge.bulk_queries.queue import QueryBatchQueue
from koinon.knowledge.bulk_queries.service import QueryBatches
from koinon.knowledge.connections.entities import KnowledgeConnection
from koinon.knowledge.connections.repositories import KnowledgeConnectionRepository
from koinon.knowledge.entities import DomainBinding
from koinon.knowledge.repositories import DomainBindingRepository

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
async def publication(claimed_login_database, tmp_path, monkeypatch):
    from koinon.knowledge.bulk_queries.native_repository import NativeQueryRepository

    primary_uri, login, admin = claimed_login_database
    owner = make_url(primary_uri).set(username=admin.info.user)
    owner_uri = owner.render_as_string(hide_password=False)
    values = config()
    stage = tmp_path / "stage"
    stage.mkdir(mode=0o700)
    values["koinon"]["storage"] = {
        "documents": {"root": str(tmp_path / "documents")},
        "structured": {"root": str(tmp_path / "structured")},
    }
    values["koinon"]["knowledge"]["bulk"] = {"storage_root": str(stage)}
    values["pyfly"] = {
        "data": {
            "relational": {
                "url": owner_uri,
                "enabled": True,
                "ddl-auto": "none",
                "datasources": {
                    name: {"url": owner_uri}
                    for name in ("canon", "canon_admin", "structured", "structured_admin")
                },
            }
        }
    }
    context = create_application(values).state.context
    await context.start()
    tenant = "tenant-" + uuid4().hex
    subject = "issuer|owner"
    catalog = context.get_bean(CatalogService)
    native_logins = {domain: domain + "_" + uuid4().hex[:14] for domain in ("canon", "structured")}
    for login_name in native_logins.values():
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOINHERIT").format(sql.Identifier(login_name)))
    try:
        await context.get_bean(TenantRepository).save(Tenant(id=tenant, name=tenant))
        await context.get_bean(MembershipRepository).save(
            Membership(id=uuid4().hex, subject=subject, tenant_id=tenant, role="admin")
        )
        workspace = await catalog.create(subject, tenant, kind="workspace", name="Worker acceptance")
        project = await catalog.create(
            subject, tenant, kind="project", name="Project", parent_id=workspace.id
        )
        parent = await catalog.create(subject, tenant, kind="collection", name="Files", parent_id=project.id)
        provider = uuid4().hex
        await context.get_bean(ProviderRepository).save(
            Provider(
                id=provider,
                tenant_id=tenant,
                name="Offline recovery",
                kind="ollama",
                base_url="http://unresolved.invalid",
                model_ids=["model"],
                enabled=True,
                revision=1,
                validated_revision=1,
            )
        )
        for role in (
            "documents.embedding",
            "structured.embedding",
            "structured.grounding",
            "structured.generation",
            "structured.explainer",
            "structured.critic",
        ):
            await context.get_bean(KnowledgeConnectionRepository).save(
                KnowledgeConnection(
                    id=uuid4().hex,
                    tenant_id=tenant,
                    workspace_id=workspace.id,
                    scope_key=workspace.id,
                    domain=role.split(".")[0],
                    role=role,
                    mode="provider",
                    provider_id=provider,
                    model_id="model",
                    dimensions=768 if role.endswith("embedding") else None,
                    embedding_fingerprint="f" * 64 if role.endswith("embedding") else None,
                    created_by=subject,
                    updated_by=subject,
                )
            )
        for key, value in {
            "KOINON_CLAIMED_DATABASE_URL": primary_uri,
            "KOINON_CLAIMED_DATABASE_ROLE": login,
            "KOINON_CANON_DATABASE_URL": owner.set(username=native_logins["canon"]).render_as_string(
                hide_password=False
            ),
            "KOINON_STRUCTURED_DATABASE_URL": owner.set(
                username=native_logins["structured"]
            ).render_as_string(hide_password=False),
            "KOINON_ANSWER_PROOFS_ENABLED": "true",
            "PYFLY_KOINON_CONTENT_SOURCES_ENABLED": "true",
            "PYFLY_KOINON_CONTENT_SOURCES_SYNCHRONIZATION_ENABLED": "true",
            "KOINON_OIDC_ISSUER": "https://identity.example.test/realms/koinon",
            "KOINON_SCHEMA_POLICY": "none",
            "KOINON_STRUCTURED_STORAGE_ROOT": str(tmp_path / "structured"),
            "KOINON_DOCUMENT_STORAGE_ROOT": str(tmp_path / "documents"),
            "PYFLY_KOINON_KNOWLEDGE_BULK_STORAGE_ROOT": str(stage),
        }.items():
            monkeypatch.setenv(key, value)
        yield SimpleNamespace(
            subject=subject,
            tenant=tenant,
            workspace=workspace,
            parent=parent,
            project=project,
            catalog=catalog,
            context=context,
            login=login,
            admin=admin,
            native_logins=native_logins,
            operations=context.get_bean(NativeQueryRepository),
            tmp_path=tmp_path,
        )
    finally:
        await context.stop()
        for login_name in native_logins.values():
            name = sql.Identifier(login_name)
            admin.execute(sql.SQL("DROP OWNED BY {}").format(name))
            admin.execute(sql.SQL("DROP ROLE {}").format(name))


async def bind(env, entity, domain, native, workspace):
    await env.context.get_bean(DomainBindingRepository).save(
        DomainBinding(
            id=str(uuid4()),
            tenant_id=env.tenant,
            catalog_id=entity.id,
            workspace_id=env.workspace.id,
            domain=domain,
            entity_kind=entity.kind,
            native_id=str(native),
            native_workspace_id=str(workspace),
            created_by=env.subject,
        )
    )


async def recover(env, kind, lease, native_tables, *, expected=("succeeded", None), denied=False):
    provision = runpy.run_path(str(ROOT / "deploy/provision_roles.py"))
    grant = provision["grant_claimed_executor_role"]
    grant(env.admin, env.login)
    grant(env.admin, env.login, check=True)
    native_login = env.native_logins["canon" if kind == "bulk" else "structured"]
    for table in native_tables:
        env.admin.execute(
            sql.SQL("GRANT SELECT ON {} TO {}").format(sql.Identifier(table), sql.Identifier(native_login))
        )
    assert not env.admin.execute(
        "SELECT has_function_privilege(%s,'public.koinon_publish_release_proof(text,text,text,integer)',"
        "'EXECUTE')",
        (env.login,),
    ).fetchone()[0]
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-B",
        "-m",
        f"koinon.knowledge.{kind}.worker",
        "--claimed-item",
        lease.item_id,
        "--worker",
        lease.worker_id,
        "--attempt",
        str(lease.attempt),
        "--deadline-seconds",
        "80",
        "--lease-expires-at",
        lease.expires_at.isoformat(),
        env=claimed_child_environment(),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, error = await asyncio.wait_for(process.communicate(), 90)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if denied:
        assert process.returncode != 0 and b"AccessDenied" in error, error.decode()[-2500:]
    else:
        assert process.returncode == 0, error.decode()[-2500:]
    actual = env.admin.execute(
        "SELECT status,error FROM lattice_jobs WHERE id=%s", (lease.job_id,)
    ).fetchone()
    assert actual == expected, actual


async def test_claimed_query_recovers_an_exact_persisted_result(publication):
    from flyquery.models.entities.queries import Query

    env = publication
    source = await env.catalog.create(
        env.subject, env.tenant, kind="source", name="Data", parent_id=env.parent.id
    )
    dataset = await env.catalog.create(
        env.subject, env.tenant, kind="dataset", name="Dataset", parent_id=source.id
    )
    workspace_id, dataset_id = uuid4(), uuid4()
    await bind(env, env.workspace, "structured", workspace_id, workspace_id)
    await bind(env, dataset, "structured", dataset_id, workspace_id)
    env.admin.execute(
        "INSERT INTO flyquery_workspaces(id,tenant_id,slug,name) VALUES(%s,%s,'main','Main')",
        (workspace_id, env.tenant),
    )
    env.admin.execute(
        "INSERT INTO flyquery_datasets(id,tenant_id,workspace_id,name) VALUES(%s,%s,%s,'Data')",
        (dataset_id, env.tenant, workspace_id),
    )
    request = QueryBatchCreate.model_validate(
        {
            "workspace_id": env.workspace.id,
            "items": [{"client_item_id": "one", "dataset_id": dataset.id, "question": "Count rows"}],
        }
    )
    await env.context.get_bean(QueryBatches).create(env.subject, env.tenant, request, "create")
    lease = await env.context.get_bean(QueryBatchQueue).claim("accepted-query")
    assert lease is not None
    identity = BulkQueryNative.identity(lease)
    query_id = uuid4()
    with native_scope("structured", env.tenant, str(workspace_id), env.subject):
        async with env.operations.write() as unit:
            await unit.admit(identity)
            unit.session.add(
                Query(
                    id=query_id,
                    tenant_id=env.tenant,
                    workspace_id=workspace_id,
                    dataset_id=dataset_id,
                    question=lease.question,
                    executed_sql="SELECT 1",
                    execution_status="OK",
                    row_count=1,
                    elapsed_ms=1,
                    finalised_at=datetime.now(UTC),
                )
            )
            await unit.session.flush()
            receipt = await unit.commit(
                identity,
                BatchQueryOutcome(
                    query_id=query_id,
                    execution_status="OK",
                    sql="SELECT 1",
                    preview=[{"value": 1}],
                    row_count=1,
                    elapsed_ms=1,
                    knowledge_settings_snapshot=lease.policy,
                ),
            )
    assert receipt.result.query_id == query_id
    await recover(env, "bulk_queries", lease, ["flyquery_bulk_query_operations", "flyquery_queries"])
    stored = env.admin.execute(
        "SELECT native_commit_json FROM koinon_query_batch_items WHERE id=%s", (lease.item_id,)
    ).fetchone()[0]
    assert stored["query_id"] == str(query_id)


@pytest.fixture
async def committed_document(publication, monkeypatch):
    env = publication
    monkeypatch.syspath_prepend(str(ROOT / "backend/tests/integrations/content_sources"))
    from test_folder_sync_execution_postgres import document_pipeline

    native_id = uuid4().hex
    await bind(env, env.workspace, "canon", native_id, native_id)
    content = b"The archived handbook describes the review process."
    request = FileBatchCreate.model_validate(
        {
            "destination": {
                "workspace_id": env.workspace.id,
                "project_id": env.project.id,
                "parent_id": env.parent.id,
            },
            "items": [
                {
                    "client_item_id": "one",
                    "filename": "handbook.md",
                    "mode": "document",
                    "size_bytes": len(content),
                    "sha256": sha256(content).hexdigest(),
                }
            ],
        }
    )
    files = env.context.get_bean(FileBatches)
    batch = await files.create(env.subject, env.tenant, request, "file-create")
    item = (await files.items(env.subject, env.tenant, batch.id)).items[0]
    await files.stage(env.subject, env.tenant, batch.id, item.id, content, "file-upload")
    ready = await files.get(env.subject, env.tenant, batch.id)
    await files.submit(
        env.subject, env.tenant, batch.id, BulkAction(expected_revision=ready.revision), "file-submit"
    )
    queue = env.context.get_bean(BulkQueue)
    lease = await queue.claim("accepted-file")
    assert lease is not None
    current = SimpleNamespace(
        lease=lease,
        files=files,
        queue=queue,
        producer=SimpleNamespace(
            review=SimpleNamespace(context=env.context),
            writer=SimpleNamespace(authority=SimpleNamespace(catalog=env.catalog)),
        ),
    )
    native = env.context.get_bean(DataSourceRegistry).get("canon")
    port, _, _ = await document_pipeline(
        current,
        native,
        env.tmp_path,
        create_schema=False,
        workspace_id=native_id,
        embedding_set_id=uuid4().hex,
    )
    await port.reserve(lease)
    receipt = await port.execute(lease, content)
    assert receipt.sha256 == sha256(content).hexdigest()
    tables = [
        "canon_sources",
        "canon_source_versions",
        "canon_source_artifacts",
        "canon_source_extractions",
        "canon_workspaces",
        "canon_embedding_sets",
    ]
    return env, queue, lease, receipt, tables


async def test_claimed_file_recovers_an_exact_native_document(committed_document):
    env, _, lease, receipt, tables = committed_document
    with psycopg.connect(env.admin.info.dsn) as blocker:
        blocker.execute("SELECT pg_advisory_xact_lock(hashtext('koinon.bulk'), hashtext('catalog-write.v1'))")
        child = asyncio.create_task(recover(env, "bulk", lease, tables))
        try:
            async with asyncio.timeout(60):
                while not blocker.execute(
                    "SELECT EXISTS(SELECT FROM pg_locks WHERE locktype='advisory' AND NOT granted "
                    "AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))"
                ).fetchone()[0]:
                    assert not child.done(), "Child bypassed the catalog writer queue"
                    await asyncio.sleep(0.01)
            blocker.execute("SELECT id FROM lattice_jobs WHERE id=%s FOR UPDATE NOWAIT", (lease.job_id,))
        finally:
            blocker.rollback()
            await child
    stored = env.admin.execute(
        "SELECT receipt_json FROM koinon_bulk_items WHERE id=%s", (lease.item_id,)
    ).fetchone()[0]
    assert stored["native_asset_id"] == receipt.native_asset_id and stored["sha256"] == receipt.sha256


@pytest.mark.parametrize("outcome", ["success", "changed", "revoked", "exhausted"])
async def test_claimed_file_defers_only_its_exact_native_receipt(committed_document, outcome):
    env, queue, lease, receipt, tables = committed_document
    if outcome == "exhausted":
        env.admin.execute("UPDATE lattice_jobs SET max_attempts=2 WHERE id=%s", (lease.job_id,))
    with psycopg.connect(env.admin.info.dsn) as blocker:
        blocker.execute("SELECT revision FROM koinon_release_integrity_revision WHERE id=1 FOR UPDATE")
        await recover(env, "bulk", lease, tables, expected=("running", None))
    pending = env.admin.execute(
        "SELECT worker_id, lease_until > CURRENT_TIMESTAMP, attempts FROM lattice_jobs WHERE id=%s",
        (lease.job_id,),
    ).fetchone()
    assert pending == (None, True, 1)
    assert await queue.claim("too-early") is None
    if outcome == "changed":
        # Model disagreement with the persisted receipt without rewriting immutable Canon history.
        env.admin.execute(
            "UPDATE lattice_jobs SET result=%s WHERE id=%s",
            (psycopg.types.json.Json({"committed_receipt_sha256": "0" * 64}), lease.job_id),
        )
    if outcome == "success":
        # The retry can read native receipts but can no longer open the staged file.
        stage = env.tmp_path / "stage"
        assert any(entry.is_file() for entry in stage.rglob("*"))
        stage.rename(env.tmp_path / "unavailable-stage")
        stage.mkdir(mode=0o700)
        # Wait for the database deadline so the normal poller can recover without a clock override.
        with psycopg.connect(env.admin.info.dsn) as timer:
            timer.execute("SET LOCAL statement_timeout = '7s'")
            timer.execute(
                "SELECT pg_sleep(GREATEST(EXTRACT(epoch FROM lease_until-clock_timestamp()), 0)) "
                "FROM lattice_jobs WHERE id=%s",
                (lease.job_id,),
            )
    else:
        env.admin.execute(
            "UPDATE lattice_jobs SET lease_until=CURRENT_TIMESTAMP WHERE id=%s", (lease.job_id,)
        )
    claims = await asyncio.gather(queue.claim("retry-a"), queue.claim("retry-b"))
    (fresh,) = (claim for claim in claims if claim is not None)
    assert fresh.job_id == lease.job_id and fresh.attempt == lease.attempt + 1
    if outcome == "revoked":
        from koinon.catalog.errors import AccessDenied

        env.admin.execute("DELETE FROM lattice_memberships WHERE tenant_id=%s", (env.tenant,))
        with pytest.raises(AccessDenied):
            await queue.check(fresh)
        await recover(env, "bulk", fresh, tables, expected=("running", None), denied=True)
    elif outcome == "exhausted":
        with psycopg.connect(env.admin.info.dsn) as blocker:
            blocker.execute("SELECT revision FROM koinon_release_integrity_revision WHERE id=1 FOR UPDATE")
            await recover(env, "bulk", fresh, tables, expected=("failed", "BULK_RECEIPT_BUSY"))
    elif outcome == "changed":
        await recover(env, "bulk", fresh, tables, expected=("failed", "BULK_NATIVE_RECEIPT_CONFLICT"))
    else:
        await recover(env, "bulk", fresh, tables)
        # A supervisor that missed the successful child return can no longer fail the settled job.
        with pytest.raises(ConflictException, match="lease|attempt"):
            await queue.failed(fresh, code="BULK_CHILD_OUTCOME_UNCONFIRMED", unknown=True)
    assert await queue.claim("after-recovery") is None
    assert env.admin.execute(
        "SELECT count(*) FROM canon_source_versions WHERE operation_id=%s", ("upload:" + lease.source_id,)
    ).fetchone() == (1,)
    stored = env.admin.execute("SELECT receipt_json FROM koinon_bulk_items WHERE id=%s", (lease.item_id,))
    if outcome == "success":
        assert stored.fetchone()[0]["source_version_id"] == receipt.source_version_id
        from koinon.security.authority import primary_authority

        async with primary_authority(read_only=True):
            _, active, actor_active = await queue.records.admission_counts(env.tenant, env.subject)
        assert (active, actor_active) == (0, 0)
    else:
        assert stored.fetchone() == (None,)
    if outcome in {"changed", "exhausted"}:
        files = env.context.get_bean(FileBatches)
        descriptor = await files.processing_recovery(env.subject, env.tenant, lease.batch_id, lease.item_id)
        if outcome == "changed":
            assert descriptor.operation is None and descriptor.reason_code == "BULK_NATIVE_RECEIPT_CONFLICT"
            with pytest.raises(ConflictException, match="Pending native receipt changed") as changed:
                await files.intakes.get().acknowledge_committed(fresh, receipt)
            assert changed.value.code == "BULK_NATIVE_RECEIPT_CONFLICT"
        else:
            assert descriptor.operation == "acknowledge_commit"
            await files.recover_processing(
                env.subject,
                env.tenant,
                lease.batch_id,
                lease.item_id,
                BulkRecoveryAction(
                    expected_revision=descriptor.batch_revision, operation="acknowledge_commit"
                ),
                "verified-receipt",
            )
            assert env.admin.execute(
                "SELECT receipt_json->>'source_version_id' FROM koinon_bulk_items WHERE id=%s",
                (lease.item_id,),
            ).fetchone() == (receipt.source_version_id,)
            assert env.admin.execute(
                "SELECT status,error FROM lattice_jobs WHERE id=%s", (lease.job_id,)
            ).fetchone() == ("succeeded", None)


async def test_historical_failed_commit_requires_verified_operator_recovery(committed_document):
    env, queue, lease, receipt, _ = committed_document
    await queue.failed(lease, code="dbapi", unknown=True)
    assert await queue.claim("no-mass-requeue") is None
    files = env.context.get_bean(FileBatches)
    descriptor = await files.processing_recovery(env.subject, env.tenant, lease.batch_id, lease.item_id)
    assert descriptor.operation == "acknowledge_commit"
    await files.recover_processing(
        env.subject,
        env.tenant,
        lease.batch_id,
        lease.item_id,
        BulkRecoveryAction(expected_revision=descriptor.batch_revision, operation="acknowledge_commit"),
        "verify-historical",
    )
    assert env.admin.execute(
        "SELECT receipt_json->>'source_version_id' FROM koinon_bulk_items WHERE id=%s",
        (lease.item_id,),
    ).fetchone() == (receipt.source_version_id,)
    assert env.admin.execute(
        "SELECT status,error FROM lattice_jobs WHERE id=%s", (lease.job_id,)
    ).fetchone() == ("succeeded", None)
