# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Reconcile a real PDF, retained under legal hold, from an explicitly upgraded folder."""

import asyncio
import hashlib
import json
import os
import secrets
from contextlib import AsyncExitStack, asynccontextmanager, closing
from dataclasses import asdict, replace
from functools import partial
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid4, uuid5

import boto3
import psycopg
import pymupdf
import pytest
from flycanon.core.services.sources.lineage.dtos import SourcePublicationBinding
from flycanon.data import TenantGucCustomizer
from koinon_storage.retention import OriginalIdentity
from provider_http_fixture import PDF, Entry
from provider_http_fixture import provider_http as provider_http
from psycopg import sql
from psycopg.types.json import Jsonb
from pyfly.core import Config
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from test_adoption_verifier_native import verification_logins
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_adoption_schema_postgres import upgrade_and_resume
from test_folder_sync_execution_postgres import document_pipeline
from test_legacy_source_boundary_postgres import deployed_roles as deployed_roles
from test_mapping_policy_service import empty_listing as empty_listing
from test_mapping_review import review as review
from test_provider_observation import SHARED_FOLDER_ID
from test_provider_observation import connection_installation as connection_installation
from test_provider_observation import socket_dir as socket_dir
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_migration_postgres import load
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import claimed_source_file as claimed_source_file
from test_sync_publication_service import producer as producer
from test_sync_publication_service import source_files as source_files

from koinon.integrations.content_sources.adoption_runner import worker_verification_socket
from koinon.integrations.content_sources.adoption_socket import AdoptionClient
from koinon.integrations.content_sources.provider_observation import (
    ProviderObservationClient,
    ProviderObservationSocket,
)
from koinon.integrations.content_sources.provider_observation_host import (
    DelegatedProviderObservation,
    ProviderObservationRecords,
)
from koinon.storage.retained_originals import ManagedRetentionResource

pytestmark = pytest.mark.integration


async def publish_file(value, roles, source_sessions, tmp_path, monkeypatch, content):
    import test_source_publication_baselines_postgres as legacy
    from test_structure_publication_postgres import prepare

    registry = value.producer.review.context.get_bean(DataSourceRegistry)
    canon = registry.register(
        "canon", roles["KOINON_CANON_DATABASE_URL"].set(drivername="postgresql+asyncpg")
    )
    registry.add_customizer(TenantGucCustomizer("canon"), datasource="canon")
    scoped = SimpleNamespace(**{**vars(value), "lease": replace(value.lease, tenant_id="retained")})
    port, _, _ = await document_pipeline(
        scoped, canon, tmp_path, create_schema=False, workspace_id="native-space"
    )
    observation = {
        "ancestry": [SHARED_FOLDER_ID],
        "item": dict(
            kind="file",
            item_id="remote-file",
            version="v1",
            parents=[SHARED_FOLDER_ID],
            name="Report.pdf",
            mime_type=PDF,
            scope=dict(
                account=dict(provider="google_drive", subject="provider-alice", tenant_id=None),
                drive_id="drive",
            ),
        ),
    }
    request = dict(
        connection_id="connection",
        drive_id="drive",
        root_id=SHARED_FOLDER_ID,
        destination=dict(workspace_id="workspace", project_id="project", parent_id="folder"),
        recursive=True,
    )
    from flycanon.config import CanonSettings
    from flyquery.config import FlyquerySettings

    from koinon.integrations.content_sources.file_processing import accept_folder_processing_policy
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.mapping_v2_dtos import (
        FolderProcessingPolicyInput,
        current_folder_processing,
    )

    context = value.producer.review.context
    document = context.get_bean(CanonSettings)
    document.pii_policy = "disabled"
    document.embedding_dimensions = 64
    context.get_bean(FlyquerySettings).pii_scanner = "disabled"
    mappings = context.get_bean(SourceMappings)
    capabilities = current_folder_processing(mappings.processing)
    accepted = accept_folder_processing_policy(
        FolderProcessingPolicyInput(
            kind="by_file_type", routing_revision=capabilities.routing_revision, included_formats=[".pdf"]
        ),
        capabilities,
    )
    selected = {
        **request,
        "schema_version": 2,
        "source_kind": "folder",
        "hierarchy": "flatten",
        "removal_policy": "pause_for_review",
        "processing_policy": accepted.model_dump(mode="json"),
    }
    original_policy = legacy.policy
    processor = accepted.processor_revisions["document"]

    def policy(db, mapping="mapping", **options):
        options["policy_json"] = {
            **(options.get("policy_json") or {}),
            "root_kind": "folder",
            "processing_revision": processor,
        }
        return original_policy(db, mapping, **options)

    monkeypatch.setattr(legacy, "policy", policy)
    monkeypatch.setattr(legacy, "job_and_run", partial(legacy.job_and_run, processing_revision=processor))
    _, uri = source_sessions
    path = tmp_path / "historical.pdf"
    path.write_bytes(content)
    sha = hashlib.sha256(content).hexdigest()
    with psycopg.connect(uri) as primary:
        primary.execute("UPDATE lattice_catalog SET project_id=NULL WHERE id='workspace'")
        primary.execute("UPDATE lattice_catalog SET kind='collection' WHERE id='folder'")
        primary.execute(
            "UPDATE koinon_content_objects SET remote_kind='file',remote_name='Report.pdf',"
            "remote_parent_id=%s,remote_ancestry_json=%s WHERE id='origin'",
            (SHARED_FOLDER_ID, Jsonb([SHARED_FOLDER_ID])),
        )
        source, asset, _ = legacy.reserve_document(
            primary,
            request=request,
            event=observation,
            catalog_name="Report.pdf",
            content_sha256=sha,
            content_size=len(content),
        )
        legacy.pin(primary, source, "source")
        legacy.pin(primary, asset, "asset")
        _, digest = legacy.freeze(primary)
    raw = await port.facade().domains.ingest_document(
        tenant_id="retained",
        workspace_id="native-space",
        filename="Report.pdf",
        content=None,
        content_file=path,
        actor="issuer|alice",
        source_catalog_id=source,
        _source_publication=SourcePublicationBinding("attempt", digest),
    )
    receipt = {
        **legacy.native_receipt(digest),
        "sha256": sha,
        "size_bytes": len(content),
        "native_source_id": raw["source_id"],
        "native_asset_id": raw["source_id"],
        "object_key": raw["object_store_key"],
        "n_chunks": raw["n_chunks"],
        "source_version_id": raw["source_version_id"],
        "extraction_id": raw["extraction_id"],
    }
    resource = value.managed_originals().resource
    route, writer = await resource.open()
    original = OriginalIdentity(
        uuid5(NAMESPACE_URL, "urn:koinon:retained-original:attempt"), "sources/attempt", len(content), sha
    )
    reference = await writer.create_file(original, path)
    with psycopg.connect(uri) as primary:
        ack = legacy.publish_document(primary, digest, receipt=receipt)
        primary.commit()
        prepare(primary, acknowledgement=ack, initial=observation, current=observation)
        primary.execute("INSERT INTO koinon_content_original_reservations VALUES('attempt',%s)", (route,))
        primary.execute(
            "INSERT INTO koinon_content_original_versions VALUES('attempt',%s,%s,%s,%s)",
            (reference.endpoint, reference.namespace, reference.key, reference.version_id),
        )
        primary.execute(
            "INSERT INTO lattice_memberships(id,subject,tenant_id,workspace_id,role,active,created_at) "
            "VALUES('adopt-editor','issuer|alice','retained','workspace','editor',true,now())"
        )
        primary.commit()
        upgrade_and_resume(primary, selected=selected)
    return resource.settings, receipt, reference


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_resumed_folder_accepts_exact_provider_and_held_pdf(
    connection_installation,
    source_sessions,
    source_database,
    deployed_roles,
    claimed_source_file,
    tmp_path,
    monkeypatch,
    provider_http,
    socket_dir,
    minio,
):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Qualified folder publication")
        content = pdf.tobytes()
    settings, receipt, reference = await publish_file(
        claimed_source_file, deployed_roles, source_sessions, tmp_path, monkeypatch, content
    )
    target, _, _ = source_database
    _, uri = source_sessions
    provider_http.put(Entry(SHARED_FOLDER_ID, "Folder", "drive"))
    provider_http.put(Entry("remote-file", "Report.pdf", SHARED_FOLDER_ID, PDF, content))
    configure_reader(minio[1], reference.namespace, reference.key, monkeypatch)
    with verification_logins(target) as records:
        try:
            async with publisher_login(deployed_roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]):
                await reconcile_pdf(
                    records,
                    target,
                    settings,
                    uri,
                    socket_dir,
                    provider_http,
                    connection_installation,
                    receipt,
                    reference,
                    content,
                    minio,
                    claimed_source_file.producer.review.context,
                )
        finally:
            await records.close()


def configure_reader(credentials, bucket, key, monkeypatch):
    with closing(boto3.client("sts", **credentials)) as sts:
        scoped = sts.assume_role(
            RoleArn="arn:aws:iam::123456789012:role/folder-verifier",
            RoleSessionName="folder-verifier",
            Policy=json.dumps(
                {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": ["s3:GetObjectVersion", "s3:GetObject", "s3:GetObjectLegalHold"],
                            "Resource": f"arn:aws:s3:::{bucket}/{key}",
                        }
                    ],
                }
            ),
            DurationSeconds=900,
        )["Credentials"]
    monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)
    for name, key in (
        ("AWS_ACCESS_KEY_ID", "AccessKeyId"),
        ("AWS_SECRET_ACCESS_KEY", "SecretAccessKey"),
        ("AWS_SESSION_TOKEN", "SessionToken"),
    ):
        monkeypatch.setenv(name, scoped[key])


@asynccontextmanager
async def publisher_login(url):
    from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
    from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(url.set(drivername="postgresql+asyncpg"))
    registry = TransactionManagerRegistry()
    registry.register(SqlAlchemyTransactionManager(sessionmaker=async_sessionmaker(engine), name="primary"))
    try:
        async with engine.connect() as connection:
            identity = await connection.execute(
                text(
                    "SELECT current_user, session_user, rolsuper, rolbypassrls FROM pg_roles "
                    "WHERE rolname=current_user"
                )
            )
            assert identity.one() == (url.username, url.username, False, False)
        with bind_registry(registry):
            yield
    finally:
        await engine.dispose()


def resumed_worker(context, uri, client):
    from koinon.catalog.repositories import CatalogRepository, MembershipRepository, TenantRepository
    from koinon.catalog.service import CatalogService
    from koinon.integrations.content_sources.account_operations import SourceAccountOperations
    from koinon.integrations.content_sources.mapping_repository import SourceMappingRepository
    from koinon.integrations.content_sources.mapping_service import SourceMappings
    from koinon.integrations.content_sources.sync_controls import SourceControlRepository
    from koinon.integrations.content_sources.sync_execution import SourceRunLease
    from koinon.integrations.content_sources.sync_worker import SourceSyncWorker
    from koinon.integrations.content_sources.worker_repository import SqlWorkerOperations
    from koinon.knowledge.bulk.authority import BulkAuthority
    from koinon.knowledge.bulk.ports import SourceIntakeAdmission, SourceIntakeItem
    from koinon.knowledge.bulk.repositories import BulkRepository

    with psycopg.connect(uri) as db:
        deadline, page, index, digest = db.execute(
            "SELECT j.lease_until,o.page_sequence,o.item_sequence,o.event_sha256 FROM "
            "lattice_jobs j CROSS JOIN koinon_content_sync_observations o "
            "WHERE j.id='updated-job' AND o.id='updated-observation'"
        ).fetchone()
    admission = SourceIntakeAdmission(
        "retained",
        "issuer|alice",
        "mapping",
        2,
        1,
        "updated-run",
        ("workspace", "project", "folder"),
        (SourceIntakeItem("origin", 2, "v1", "updated-observation", "updated-work", page, index, digest),),
    )
    lease = SourceRunLease(
        "retained",
        "issuer|alice",
        "mapping",
        "updated-run",
        "updated-job",
        "structure-worker",
        1,
        2,
        1,
        "updated-policy",
        deadline,
        False,
    )
    settings = context.get_bean(SourceMappings)
    catalog = CatalogService(TenantRepository(), MembershipRepository(), CatalogRepository())
    mappings = SourceMappings(
        BulkAuthority(catalog, BulkRepository()),
        settings.connections,
        settings.browser,
        SourceMappingRepository(),
        SourceControlRepository(),
        settings.processing,
    )
    accounts = SourceAccountOperations(mappings.connections)
    operations = SqlWorkerOperations(mappings, accounts)
    worker = SourceSyncWorker(
        mappings, None, None, None, None, None, None, accounts, None, operations, adoption=client
    )
    return worker, admission, lease


@asynccontextmanager
async def verifier_clients(
    records,
    target,
    settings,
    uri,
    socket_dir,
    provider_http,
    connection_installation,
    reader_credentials=None,
    *,
    paused_publisher=None,
):
    observer_role = "adoption_observer_" + uuid4().hex[:16]
    password = secrets.token_urlsafe(32)
    obs_records = ProviderObservationRecords(
        target.set(username=observer_role, password=password), observer_role
    )
    with psycopg.connect(uri) as primary:
        primary.execute(
            sql.SQL("CREATE ROLE {} LOGIN NOINHERIT PASSWORD {}").format(
                sql.Identifier(observer_role), sql.Literal(password)
            )
        )
        grants = load("deploy/provision_roles.py")
        grants.grant_provider_observation(primary, observer_role)
        grants.grant_folder_verifier(primary, records.primary_role, check=True)
        if paused_publisher is not None:
            grants.grant_folder_verifier_consumer(primary, paused_publisher)
            grants.grant_folder_verifier_consumer(primary, paused_publisher, check=True)
    bucket_reader = ManagedRetentionResource(
        Config(
            {
                "koinon": {
                    "process": {"role": "folder_verifier"},
                    "storage": {"retained-originals": asdict(settings)},
                }
            }
        )
    )
    try:
        if reader_credentials is not None:
            credentials, namespace, key, monkeypatch = reader_credentials
            with monkeypatch.context() as env:
                configure_reader(credentials, namespace, key, env)
                await bucket_reader.open_reader()
        await obs_records.ready()
        provider = DelegatedProviderObservation(obs_records, provider_http, connection_installation)
        provider_socket = ProviderObservationSocket(provider, peer_uid=os.getuid())
        observer_path = str(socket_dir / "provider.sock")
        async with await asyncio.start_unix_server(provider_socket.handle, observer_path, limit=1024):
            observer = ProviderObservationClient(observer_path, expected_uid=os.getuid())
            await records.ready()
            slots = asyncio.Semaphore(2)
            endpoint = worker_verification_socket(
                records, bucket_reader, observer, peer_uid=os.getuid(), slots=slots
            )
            path = str(socket_dir / "verify.sock")
            async with AsyncExitStack() as stack:
                await stack.enter_async_context(
                    await asyncio.start_unix_server(endpoint.handle, path, limit=1024)
                )
                paused_client = None
                if paused_publisher is not None:
                    from koinon.integrations.content_sources.adoption_verification import (
                        PausedFolderVerification,
                    )
                    from koinon.integrations.content_sources.paused_verification_records import (
                        PausedVerificationRecords,
                    )
                    from koinon.integrations.content_sources.paused_verification_socket import (
                        PausedVerificationClient,
                        PausedVerificationSocket,
                    )

                    paused_records = PausedVerificationRecords(records)
                    await paused_records.ready()
                    verifier = PausedFolderVerification(paused_records, bucket_reader, observer)
                    paused_socket = PausedVerificationSocket(verifier, peer_uid=os.getuid(), slots=slots)
                    paused_path = str(socket_dir / "api.sock")
                    await stack.enter_async_context(
                        await asyncio.start_unix_server(paused_socket.handle, paused_path, limit=1024)
                    )
                    paused_client = PausedVerificationClient(paused_path, expected_uid=os.getuid())
                yield AdoptionClient(path, expected_uid=os.getuid()), paused_client
    finally:
        await bucket_reader.close()
        await obs_records.engine.dispose()
        with psycopg.connect(uri) as db:
            db.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(observer_role)))
            db.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(observer_role)))


async def reconcile_pdf(
    records,
    target,
    settings,
    uri,
    socket_dir,
    provider_http,
    connection_installation,
    receipt,
    reference,
    content,
    minio,
    context,
):
    async with verifier_clients(
        records, target, settings, uri, socket_dir, provider_http, connection_installation
    ) as (client, _):
        worker, admission, lease = resumed_worker(context, uri, client)
        assert await worker.dispatch(admission, lease) == "acknowledged"
        with psycopg.connect(uri) as db:
            row = db.execute(
                "SELECT attempt_id,published_native_version_id,changed FROM "
                "koinon_content_sync_completion_evidence WHERE work_id='updated-work'"
            ).fetchone()
            assert row == ("attempt", receipt["source_version_id"], False)
            assert db.execute(
                "SELECT count(*) FROM koinon_content_imports WHERE mapping_id='mapping'"
            ).fetchone() == (1,)
        provider_http.put(Entry("remote-file", "Report.pdf", SHARED_FOLDER_ID, PDF, content + b"changed"))
        assert await worker.dispatch(admission, lease) == "unresolved"
        provider_http.put(Entry("remote-file", "Report.pdf", SHARED_FOLDER_ID, PDF, content))
        minio[0].put_object_legal_hold(
            Bucket=reference.namespace,
            Key=reference.key,
            VersionId=reference.version_id,
            LegalHold={"Status": "OFF"},
        )
        assert await worker.dispatch(admission, lease) == "unresolved"
