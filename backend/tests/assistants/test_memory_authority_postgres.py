# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Actual PostgreSQL memory observations retain JSON application authority once per ID."""

import base64
import importlib.util
import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from sqlalchemy import update
from sqlalchemy.engine import make_url
from test_service import configured

from koinon.assistants.memory.authority_repository import ChatMemoryAuthorityRepository
from koinon.assistants.memory.projections import MemoryCurrentEvidence
from koinon.authorized_applications.entities import AuthorizedApplication
from koinon.catalog.entities import CatalogEntry, Membership, Tenant
from koinon.catalog.repositories import MembershipRepository, TenantRepository
from koinon.tokens.entities import PersonalToken

pytestmark = pytest.mark.integration


@pytest.fixture
async def pg_assistants(request):
    from flycanon.config import CanonSettings
    from flyquery.config import FlyquerySettings
    from pyfly.container.scanner import scan_package
    from pyfly.context import ApplicationContext
    from pyfly.core import Config
    from pyfly.data.relational.datasource_registry import DataSourceRegistry

    import koinon.jobs.entities  # noqa: F401
    from koinon.assistants.service import AssistantService

    uri = os.environ.get("KOINON_MEMORY_AUTHORITY_TEST_PG_URL")
    if not uri:
        pytest.skip("Requires an explicitly owned PostgreSQL fixture")
    url = make_url(uri)
    assert url.host == "127.0.0.1" and url.port != 18783
    database = "memory_authority_" + uuid4().hex[:12]
    with psycopg.connect(uri, autocommit=True) as owner:
        owner.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    def drop_test_database():
        with psycopg.connect(uri, autocommit=True) as owner:
            owner.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))

    request.addfinalizer(drop_test_database)
    url = url.set(drivername="postgresql+asyncpg", database=database)
    relational_options = dict(getattr(request, "param", {}))
    migrated = relational_options.pop("migrated_primary", False)
    if relational_options.pop("retained_source", False):
        from tests.integrations.content_sources.retained_reader_fixture import (
            migrate_retained_reader_database,
        )

        migrate_retained_reader_database(url)
        migrated = True
    elif migrated:
        from alembic import command
        from sqlalchemy import create_engine

        root = Path(__file__).resolve().parents[3]
        spec = importlib.util.spec_from_file_location("assistant_test_migrations", root / "deploy/migrate.py")
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        engine = create_engine(url.set(drivername="postgresql+psycopg"))
        try:
            with engine.connect() as connection:
                command.upgrade(
                    migration.history_config(
                        "native", root / "deploy/migrations/native_versions", connection
                    ),
                    "head",
                )
                connection.commit()
        finally:
            engine.dispose()
    context = ApplicationContext(
        Config(
            {
                "pyfly": {
                    "banner": {"mode": "off"},
                    "scheduling": {"enabled": False},
                    "agentic": {"enabled": True},
                    "eda": {"provider": "memory"},
                    "data": {
                        "relational": {
                            "enabled": True,
                            "ddl-auto": "none" if migrated else "create",
                            "url": url.render_as_string(hide_password=False),
                            **relational_options,
                        }
                    },
                },
                "koinon": {
                    "assistants": {
                        "master_key": base64.urlsafe_b64encode(b"k" * 32).decode(),
                        "allowed_provider_hosts": ["127.0.0.1", "models.example.test"],
                    }
                },
            }
        )
    )
    context.container.register_instance(CanonSettings, CanonSettings(answer_mode="rag"))
    context.container.register_instance(FlyquerySettings, FlyquerySettings())
    for package in (
        "koinon.catalog",
        "koinon.organization_knowledge",
        "koinon.organization_branding",
        "koinon.assistants",
    ):
        scan_package(package, context.container)
    await context.start()
    try:
        for tenant in ("north", "south"):
            await context.get_bean(TenantRepository).save(Tenant(id=tenant, name=tenant.title()))
        await context.get_bean(MembershipRepository).save(
            Membership(id="admin", subject="issuer|admin", tenant_id="north", role="admin")
        )
        yield (
            context.get_bean(AssistantService),
            context,
            context.get_bean(DataSourceRegistry).session_factory(),
        )
    finally:
        await context.stop()


async def test_postgres_first_queued_message_page_needs_no_application(pg_assistants):
    service, _, _ = pg_assistants
    _, agent = await configured(service)
    thread = await service.create_thread("issuer|admin", "north", {"title": "First conversation"})
    assert await service.messages("issuer|admin", "north", thread["id"]) == []
    await service.submit(
        "issuer|admin",
        "north",
        thread["id"],
        {"agent_id": agent["id"], "message": "A synthetic question", "client_request_id": "first"},
    )
    messages = await service.messages("issuer|admin", "north", thread["id"])
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[0]["text"] == "A synthetic question"
    assert messages[1]["status"] == "queued"


async def test_postgres_attachment_identity_matching_keeps_real_owner_expiry_and_content_policy():
    from contextlib import contextmanager

    from pyfly.core import Config
    from pyfly.data.relational.datasource_registry import DataSourceRegistry
    from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
    from pyfly.data.transaction import TransactionManagerRegistry
    from pyfly.data.transaction.registry import bind_registry
    from pyfly.kernel import GoneException
    from sqlalchemy import event, select
    from sqlalchemy.sql.elements import Cast, Label

    from koinon.assistants.entities import ChatThread
    from koinon.assistants.repositories import ChatThreadRepository
    from koinon.assistants.scope import KnowledgeScopePolicy
    from koinon.catalog.errors import AccessDenied
    from koinon.catalog.repositories import CatalogRepository
    from koinon.catalog.service import CatalogService
    from koinon.knowledge.attachments.authority import AttachmentAuthority
    from koinon.knowledge.attachments.data import AttachmentData
    from koinon.knowledge.attachments.entities import ChatAttachment
    from koinon.knowledge.attachments.ports import AttachmentPolicyRef
    from koinon.knowledge.attachments.repositories import AttachmentRepository
    from koinon.knowledge.attachments.service import AttachmentService
    from koinon.knowledge.attachments.settings import AttachmentSettings
    from koinon.knowledge.service import KnowledgeFacade, KnowledgeSettings

    path = Path(__file__).parents[1] / "answers/test_release_proof_postgres.py"
    specification = importlib.util.spec_from_file_location("attachment_policy_fixture", path)
    fixture = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(fixture)
    with contextmanager(fixture._proof_database)("heads") as db:
        case = fixture.seed(db)
        tenant, thread = case.ids["tenant"], case.ids["thread"]
        now = datetime.now(UTC)
        with db.engine.begin() as connection:
            connection.execute(
                Membership.__table__.insert().values(
                    id="attachment-member",
                    subject="issuer|owner",
                    tenant_id=tenant,
                    role="admin",
                )
            )
            connection.execute(
                ChatAttachment.__table__.insert().values(
                    id="file",
                    tenant_id=tenant,
                    subject="issuer|owner",
                    thread_id=thread,
                    request_key="file",
                    request_hash="a" * 64,
                    filename="Private filename.txt",
                    media_type="text/plain",
                    kind="document",
                    size_bytes=42,
                    sha256="b" * 64,
                    status="ready",
                    revision=1,
                    expires_at=now + timedelta(hours=1),
                )
            )
        with psycopg.connect(str(db.url)) as owner:
            for table in (
                "koinon_chat_attachments",
                "koinon_chat_attachment_chunks",
                "koinon_chat_attachment_links",
                "koinon_chat_attachment_promotions",
                Membership.__tablename__,
                Tenant.__tablename__,
                CatalogEntry.__tablename__,
            ):
                db.provisioner.grant_table(owner, table, db.roles["api"])
            owner.execute(
                sql.SQL(
                    "GRANT EXECUTE ON FUNCTION public.koinon_release_native_hash(text,jsonb) TO {}"
                ).format(sql.Identifier(db.roles["api"]))
            )
        registry = DataSourceRegistry.for_config(
            Config(
                {
                    "pyfly": {
                        "data": {
                            "relational": {
                                "url": db.url.set(
                                    drivername="postgresql+asyncpg", username=db.roles["api"]
                                ).render_as_string(hide_password=False)
                            }
                        }
                    }
                }
            )
        )
        managers = TransactionManagerRegistry()
        managers.register(
            SqlAlchemyTransactionManager(sessionmaker=registry.primary.sessionmaker, name="primary")
        )
        observed = []

        def protected(column):
            if isinstance(column, Label):
                return protected(column.element)
            if isinstance(column, Cast):
                return protected(column.clause)
            return getattr(column, "table", None) is not None and any(
                column.shares_lineage(value) for value in (ChatAttachment.filename, ChatThread.title)
            )

        def no_protected_body(connection, statement, multiparams, params, execution_options):
            columns = tuple(getattr(statement, "selected_columns", ()))
            if columns:
                observed.append(statement)
            assert not any(protected(column) for column in columns), "Protected attachment body selected"

        event.listen(registry.primary.engine.sync_engine, "before_execute", no_protected_body)
        try:
            with bind_registry(managers):
                catalog = CatalogService(TenantRepository(), MembershipRepository(), CatalogRepository())
                authority = AttachmentAuthority(
                    ChatThreadRepository(),
                    KnowledgeScopePolicy(catalog),
                    KnowledgeFacade(catalog, None, None, KnowledgeSettings()),
                )
                data, records = AttachmentData(registry), AttachmentRepository()
                service = AttachmentService(
                    authority, data, records, None, None, None, AttachmentSettings(), None, None, None
                )
                async with data.scope("issuer|owner", tenant, thread):
                    rows = await records.selected(
                        tenant, "issuer|owner", thread, ("file",), identities_only=True
                    )
                expected = tuple(
                    AttachmentPolicyRef(
                        **{key: getattr(row, key) for key in AttachmentPolicyRef.__dataclass_fields__}
                    )
                    for row in rows
                )
                assert len(expected) == 1 and not hasattr(rows[0], "filename")
                await service.authorize_identity("issuer|owner", tenant, thread, expected)
                with pytest.raises(AccessDenied):
                    await service.authorize_identity("issuer|other", tenant, thread, expected)
                for changes in ({"filename": "changed.txt"}, {"sha256": "c" * 64}, {"revision": 2}):
                    with db.engine.begin() as connection:
                        connection.execute(
                            update(ChatAttachment).where(ChatAttachment.id == "file").values(**changes)
                        )
                    with pytest.raises(AccessDenied):
                        await service.authorize_identity("issuer|owner", tenant, thread, expected)
                    with db.engine.begin() as connection:
                        connection.execute(
                            update(ChatAttachment)
                            .where(ChatAttachment.id == "file")
                            .values(filename="Private filename.txt", sha256="b" * 64, revision=1)
                        )
                with db.engine.begin() as connection:
                    connection.execute(
                        update(ChatAttachment)
                        .where(ChatAttachment.id == "file")
                        .values(expires_at=now - timedelta(seconds=1))
                    )
                with pytest.raises(GoneException):
                    await service.authorize_identity("issuer|owner", tenant, thread, expected)
                with db.engine.begin() as connection:
                    connection.execute(
                        update(Membership).where(Membership.id == "attachment-member").values(active=False)
                    )
                with pytest.raises(AccessDenied):
                    await service.authorize_identity("issuer|owner", tenant, thread, expected)
                assert observed
                async with data.scope("issuer|owner", tenant, thread) as session:
                    with pytest.raises(AssertionError, match="Protected attachment body"):
                        await session.execute(select(ChatAttachment.filename))
        finally:
            event.remove(registry.primary.engine.sync_engine, "before_execute", no_protected_body)
            await registry.close()


async def test_postgres_application_json_is_deduplicated_with_exact_authority_filters(
    pg_assistants, monkeypatch
):
    import koinon.assistants.memory.authority_repository as authority

    _, context, factory = pg_assistants
    now = datetime.now(UTC)
    apps, tokens = [], []
    for identifier, subject, tenant, revoked, expired in (
        ("live", "issuer|admin", "north", False, False),
        ("revoked", "issuer|admin", "north", True, False),
        ("expired", "issuer|admin", "north", False, True),
        ("foreign-subject", "issuer|other", "north", False, False),
        ("foreign-tenant", "issuer|admin", "south", False, False),
        ("no-live-token", "issuer|admin", "north", False, False),
    ):
        apps.append(
            AuthorizedApplication(
                id=identifier,
                subject=subject,
                tenant_id=tenant,
                client_id="client-" + identifier,
                name=identifier,
                resource="https://resource.example.test/mcp",
                tenant_name=tenant,
                workspace_id="workspace",
                workspace_name="Research",
                scopes=["assistants:read"],
                client_registration={"nested": {"enabled": True}, "redirects": ["https://client.test"]},
                connected_at=now,
                expires_at=now + timedelta(hours=-1 if expired else 1),
                revoked_at=now if revoked else None,
            )
        )
        for suffix in ("a", "b"):
            tokens.append(
                PersonalToken(
                    id=identifier + suffix,
                    subject=subject,
                    tenant_id=tenant,
                    purpose="application",
                    authorized_application_id=identifier,
                    name="Synthetic",
                    token_hash="0" * 64,
                    prefix="unused",
                    scopes=["assistants:read"],
                    workspace_ids=["workspace"],
                    asset_ids=None,
                    resource_ids=["resource"],
                    expires_at=now
                    + timedelta(hours=-1 if identifier == "no-live-token" and suffix == "b" else 1),
                    revoked_at=now if identifier == "no-live-token" and suffix == "a" else None,
                )
            )
    async with factory() as session, session.begin():
        session.add_all(apps)
        await session.flush()
        session.add_all(tokens)
    seen = []
    original = authority.partition_material

    def capture(rows, *args):
        seen.extend(rows)
        return original(rows, *args)

    monkeypatch.setattr(authority, "partition_material", capture)
    evidence = MemoryCurrentEvidence("run", "thread", "issuer|admin", "north", {}, "livea", (), ())
    repository = context.get_bean(ChatMemoryAuthorityRepository)
    before = await repository.observe_many(
        (),
        Membership.__table__,
        None,
        "deployment",
        (evidence,),
        additional_token_ids=tuple(token.id for token in tokens),
    )
    applications = [row for row in seen if row[0] == "application"]
    assert [row[1] for row in applications] == ["live"]
    assert json.loads(applications[0][6]) == ["assistants:read"]
    assert json.loads(applications[0][8]) == {
        "nested": {"enabled": True},
        "redirects": ["https://client.test"],
    }
    assert {row[1] for row in seen if row[0] == "token"} == {
        "livea",
        "liveb",
        "revokeda",
        "revokedb",
        "expireda",
        "expiredb",
    }
    async with factory() as session, session.begin():
        await session.execute(
            update(AuthorizedApplication).where(AuthorizedApplication.id == "live").values(revoked_at=now)
        )
    seen.clear()
    after = await repository.observe_many(
        (),
        Membership.__table__,
        None,
        "deployment",
        (evidence,),
        additional_token_ids=tuple(token.id for token in tokens),
    )
    assert not [row for row in seen if row[0] == "application"]
    assert before["__current__"].current_sha256 != after["__current__"].current_sha256
