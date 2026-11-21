# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Requalify a canonical publication written by the real file worker under the deployed read grant."""

import secrets
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from flycanon.data import TenantGucCustomizer
from psycopg import sql
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from test_connection_lifecycle import lifecycle as lifecycle
from test_folder_sync_execution_postgres import document_pipeline
from test_legacy_source_boundary_postgres import deployed_roles as deployed_roles
from test_mapping_policy_service import empty_listing as empty_listing
from test_mapping_review import review as review
from test_source_migration_postgres import load
from test_source_migration_postgres import source_database as source_database
from test_sync_publication_service import claimed_source_file as claimed_source_file
from test_sync_publication_service import producer as producer
from test_sync_publication_service import source_files as source_files

from koinon.integrations.content_sources.adoption_documents import verify_document
from koinon.integrations.content_sources.adoption_postgres import FolderVerifierRecords

pytestmark = pytest.mark.integration


@contextmanager
def verification_logins(target):
    roles = load("deploy/provision_roles.py")
    primary, native = (
        target.set(username="adopt_" + uuid4().hex[:20], password=secrets.token_urlsafe(32)) for _ in range(2)
    )
    admin = target.render_as_string(hide_password=False)
    try:
        with psycopg.connect(admin, autocommit=True) as setup:
            for login in (primary, native):
                setup.execute(
                    sql.SQL("CREATE ROLE {} LOGIN NOINHERIT PASSWORD {}").format(
                        sql.Identifier(login.username), sql.Literal(login.password)
                    )
                )
            roles.grant_folder_verifier(setup, primary.username)
            roles.grant_folder_verifier_canon(setup, native.username)
        yield FolderVerifierRecords(primary, primary.username, native, native.username)
    finally:
        with psycopg.connect(admin, autocommit=True) as setup:
            for name in (native.username, primary.username):
                if setup.execute("SELECT FROM pg_roles WHERE rolname=%s", (name,)).fetchone() is not None:
                    setup.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(name)))
                    setup.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))


@pytest.mark.parametrize("lifecycle", ["postgres"], indirect=True)
async def test_real_file_publication_matches_replay_with_restricted_native_reader(
    claimed_source_file, source_database, deployed_roles, tmp_path
):
    value = claimed_source_file
    registry = value.producer.review.context.get_bean(DataSourceRegistry)
    canon = registry.register(
        "canon", deployed_roles["KOINON_CANON_DATABASE_URL"].set(drivername="postgresql+asyncpg")
    )
    registry.add_customizer(TenantGucCustomizer("canon"), datasource="canon")
    port, _, _ = await document_pipeline(value, canon, tmp_path, create_schema=False)
    original = tmp_path / "download"
    original.write_bytes(value.content)
    retained = value.managed_originals()
    port.retained = SimpleNamespace(get=lambda: retained)
    receipt = await port.execute(value.lease, None, content_file=original)
    await port.acknowledge(value.lease, receipt)
    target, _, _ = source_database
    with psycopg.connect(target.render_as_string(hide_password=False)) as primary:
        producer = primary.execute(
            "SELECT public.koinon_adoption_producer(tenant_id,mapping_id,id,published_local_revision) "
            "FROM koinon_content_objects WHERE published_native_version_id=%s",
            (receipt.source_version_id,),
        ).fetchone()[0]
    with verification_logins(target) as records:
        try:
            await records.ready()
            manifest, epoch = await records.document(
                {"tenant_id": value.lease.tenant_id, "producer": producer}
            )
            verified = await verify_document(original, manifest)
            assert verified.identity == receipt.extraction_id
            assert len(manifest.chunks) == receipt.n_chunks > 0
            assert epoch["epoch"] > 0 and epoch["installation"]
            from pyfly.kernel import ConflictException

            role = sql.Identifier(records.primary_role)
            admin_url = target.render_as_string(hide_password=False)
            with psycopg.connect(admin_url, autocommit=True) as admin:
                admin.execute(sql.SQL("GRANT USAGE ON SCHEMA structured_revision TO {}").format(role))
                with pytest.raises(ConflictException):
                    await records.ready()
                admin.execute(sql.SQL("REVOKE USAGE ON SCHEMA structured_revision FROM {}").format(role))
                await records.ready()

            with psycopg.connect(target.render_as_string(hide_password=False)) as admin:
                admin.execute(
                    sql.SQL("GRANT SELECT(secret_ciphertext) ON koinon_content_connections TO {}").format(
                        sql.Identifier(records.primary_role)
                    )
                )
            with pytest.raises(ConflictException):
                await records.ready()
        finally:
            await records.close()
