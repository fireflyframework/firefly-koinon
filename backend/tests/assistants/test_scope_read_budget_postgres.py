# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Real PostgreSQL scope reads stay bounded under simultaneous callers."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.transaction import Propagation, TransactionTemplate, current_unit_of_work
from pyfly.data.transaction.errors import UnexpectedRollbackError
from pyfly.security.context import SecurityContext
from pyfly.security.context_holder import SecurityContextHolder
from sqlalchemy import event, update
from test_memory_authority_postgres import pg_assistants as pg_assistants
from test_scope_batch_budget import scope_credential
from test_scope_read_budget import scoped_tree

from koinon.catalog.entities import CatalogEntry, Membership
from koinon.catalog.errors import AccessDenied
from koinon.corporate_identity.access import CorporateMembershipReader
from koinon.corporate_identity.entities import CorporateGrant, CorporateMapping, CorporateProvider
from koinon.corporate_identity.refresh import CorporateAccessRefresh
from koinon.corporate_identity.repositories import CorporateGrantRepository, CorporateMappingRepository
from koinon.security.authority import primary_authority
from koinon.security.settings import OidcSettings

pytestmark = pytest.mark.integration


async def managed_grants(service, session, workspaces, *, expires_at, role="viewer"):
    session.add(
        CorporateProvider(
            id="batch-provider",
            tenant_id="north",
            kind="keycloak",
            name="Managed",
            canonical_issuer="https://issuer.test",
            source_key="batch",
            status="active",
            created_by="issuer|admin",
            updated_by="issuer|admin",
        )
    )
    await session.flush()
    for index, workspace in enumerate(workspaces):
        session.add(
            CorporateMapping(
                id=f"batch-mapping-{index}",
                tenant_id="north",
                provider_id="batch-provider",
                group_id=f"group-{index}",
                group_name="Managed group",
                role=role,
                workspace_id=workspace,
                enabled=True,
                revision=1,
            )
        )
        await session.flush()
        session.add(
            CorporateGrant(
                id=f"batch-grant-{index}",
                tenant_id="north",
                provider_id="batch-provider",
                mapping_id=f"batch-mapping-{index}",
                subject="issuer|managed",
                external_subject="managed",
                workspace_id=workspace,
                role=role,
                policy_revision=1,
                mapping_revision=1,
                active=True,
                observed_at=datetime.now(UTC),
                expires_at=expires_at[index],
            )
        )
    await session.flush()
    # Directory refresh is outside this owned write unit; stored grant policy remains real.
    refresh = AsyncMock(spec=CorporateAccessRefresh)
    refresh.subject.side_effect = AssertionError("A policy write must not refresh the directory")
    service.catalog._managed_provider = None
    service.catalog._managed_memberships = CorporateMembershipReader(
        CorporateGrantRepository(),
        OidcSettings(
            issuer="https://issuer.test",
            jwks_uri="https://issuer.test/keys",
            client_id="batch",
            api_audience="api",
            authorization_uri="https://issuer.test/authorize",
            token_uri="https://issuer.test/token",
            redirect_uri="https://app.test/callback",
        ),
        refresh,
    )


@pytest.mark.parametrize("change", [{"role": "no-access"}, {"active": False}])
async def test_bulk_policy_reloads_prewarmed_native_membership_role(pg_assistants, change):
    service, _, _ = pg_assistants
    scope = await scoped_tree(service)
    async with primary_authority(read_only=False, fresh=True) as unit:
        assert unit is not None
        member = await service.catalog.membership_repository.find_by_id("admin")
        assert member.role == "admin"
        await service.catalog.authorize_identities("issuer|admin", "north", tuple(scope["asset_ids"]))
        await unit.resource.execute(
            update(Membership)
            .where(Membership.id == "admin")
            .values(**change)
            .execution_options(synchronize_session=False)
        )
        assert member.role == "admin", "The test must retain the stale ORM observation"
        assert member.active is True
        with pytest.raises(AccessDenied):
            await service.catalog.authorize_identities("issuer|admin", "north", tuple(scope["asset_ids"]))


@pytest.mark.parametrize("change", ["role", "active"])
async def test_bulk_policy_reloads_prewarmed_managed_grant_role(pg_assistants, change):
    service, _, _ = pg_assistants
    scope = await scoped_tree(service)
    async with primary_authority(read_only=False, fresh=True) as unit:
        assert unit is not None
        await managed_grants(
            service,
            unit.resource,
            [scope["workspace_id"]],
            expires_at=[datetime.now(UTC) + timedelta(hours=1)],
            role="admin",
        )
    with pytest.raises(UnexpectedRollbackError, match="marked rollback-only by AccessDenied"):
        async with primary_authority(read_only=False, fresh=True) as unit:
            assert unit is not None
            grant = await unit.resource.get(CorporateGrant, "batch-grant-0")
            assert grant.role == "admin"
            await service.catalog.authorize("issuer|managed", "north", "catalog:write", scope["workspace_id"])
            async with TransactionTemplate(
                "primary", propagation=Propagation.REQUIRES_NEW
            ).transaction() as writer:
                assert writer is not None
                if change == "role":
                    await writer.resource.execute(update(CorporateMapping).values(role="viewer", revision=2))
                    await writer.resource.execute(
                        update(CorporateGrant).values(role="viewer", mapping_revision=2)
                    )
                else:
                    await writer.resource.execute(update(CorporateGrant).values(active=False))
            assert grant.role == "admin", "The test must retain the stale ORM observation"
            assert grant.active is True
            current = await service.catalog.managed_memberships.load_managed_memberships("issuer|managed")
            assert [row.role for row in current] == (["viewer"] if change == "role" else [])
            if change == "role":
                await service.catalog.authorize_identities(
                    "issuer|managed", "north", tuple(scope["asset_ids"])
                )
            else:
                with pytest.raises(AccessDenied):
                    await service.catalog.authorize_identities(
                        "issuer|managed", "north", tuple(scope["asset_ids"])
                    )
            with pytest.raises(AccessDenied):
                await service.catalog.authorize(
                    "issuer|managed", "north", "catalog:write", scope["workspace_id"]
                )


async def test_bulk_policy_preserves_saved_managed_changes_and_workspace_bounds(pg_assistants):
    service, _, _ = pg_assistants
    scope = await scoped_tree(service)
    other = await service.catalog.create("issuer|admin", "north", kind="workspace", name="Other")
    async with primary_authority(read_only=False, fresh=True) as unit:
        assert unit is not None
        await managed_grants(
            service,
            unit.resource,
            [scope["workspace_id"]],
            expires_at=[datetime.now(UTC) + timedelta(hours=1)],
            role="admin",
        )
        grants, mappings = CorporateGrantRepository(), CorporateMappingRepository()
        grant = await grants.find_by_id("batch-grant-0")
        mapping = await mappings.find_by_id("batch-mapping-0")
        await service.catalog.authorize_identities("issuer|managed", "north", tuple(scope["asset_ids"]))
        mapping.role, mapping.workspace_id, mapping.revision = "viewer", other.id, 2
        grant.role, grant.workspace_id, grant.mapping_revision = "viewer", other.id, 2
        await mappings.save(mapping)
        await grants.save(grant)
        current = await service.catalog.managed_memberships.load_managed_memberships("issuer|managed")
        assert [(row.role, row.workspace_id) for row in current] == [("viewer", other.id)]
        await service.catalog.authorize_identities("issuer|managed", "north", (other.id,))
        with pytest.raises(AccessDenied):
            await service.catalog.authorize_identities("issuer|managed", "north", tuple(scope["asset_ids"]))
        with pytest.raises(AccessDenied):
            await service.catalog.authorize_identities("issuer|managed", "south", (other.id,))


async def test_bulk_policy_rechecks_every_expiring_resource_at_exit(pg_assistants, monkeypatch):
    import koinon.catalog.service as catalog_module

    service, _, _ = pg_assistants
    scope = await scoped_tree(service)
    other = await service.catalog.create("issuer|admin", "north", kind="workspace", name="Other")
    instant = datetime.now(UTC)

    class Clock:
        value = instant

        @classmethod
        def now(cls, tz):
            return cls.value

    async with primary_authority(read_only=False, fresh=True) as unit:
        assert unit is not None
        await managed_grants(
            service,
            unit.resource,
            [scope["workspace_id"], other.id],
            expires_at=[instant + timedelta(seconds=1), instant + timedelta(hours=1)],
        )
        original = service.catalog._require_permission

        def advance_after_other(memberships, tenant, permission, workspace, token):
            original(memberships, tenant, permission, workspace, token)
            if workspace == other.id:
                Clock.value = instant + timedelta(seconds=2)

        monkeypatch.setattr(catalog_module, "datetime", Clock)
        monkeypatch.setattr(service.catalog, "_require_permission", advance_after_other)
        with pytest.raises(AccessDenied):
            await service.catalog.authorize_identities(
                "issuer|managed", "north", (scope["asset_ids"][0], other.id)
            )


@pytest.mark.parametrize("assets", [1, 128])
@pytest.mark.parametrize("credential", ["session", "personal", "application", "registered"])
async def test_managed_scope_observations_are_bounded_per_call(pg_assistants, assets, credential):
    service, context, _ = pg_assistants
    scope = await scoped_tree(service)
    first = await service.catalog.get("issuer|admin", "north", scope["asset_ids"][0])
    for index in range(assets - 1):
        row = await service.catalog.create(
            "issuer|admin",
            "north",
            kind="dataset",
            name=f"Managed dataset {index}",
            parent_id=first.parent_id,
        )
        scope["asset_ids"].append(row.id)
    await scope_credential(service, context, scope, credential, subject="issuer|managed")
    engine = context.get_bean(DataSourceRegistry).primary.engine.sync_engine
    caller = SecurityContext(
        user_id="managed",
        attributes={
            "iss": "issuer",
            "sub": "managed",
            **({"koinon_token_id": "scope-reader"} if credential != "session" else {}),
        },
    )
    async with primary_authority(read_only=False, fresh=True) as unit:
        assert unit is not None
        await managed_grants(
            service,
            unit.resource,
            [scope["workspace_id"]],
            expires_at=[datetime.now(UTC) + timedelta(hours=1)],
        )
        statements = []

        def capture(connection, cursor, statement, parameters, execution, many):
            assert current_unit_of_work("primary") is unit
            assert service.catalog.catalog_repository._require_session() is unit.resource
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                statements.append(statement)

        event.listen(engine, "before_cursor_execute", capture)
        try:
            with SecurityContextHolder.using(caller):
                # This subject has no native grant: successful reads depend on the real managed row.
                assert (
                    await service.catalog.authorize_identities(
                        "issuer|managed", "north", tuple(scope["asset_ids"])
                    )
                    is None
                )
                bulk = tuple(statements)
                statements.clear()
                assert await service.validate_scope("issuer|managed", "north", scope) == scope
                complete_scope = tuple(statements)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
    for phase, queries, expected in (("bulk", bulk, 1), ("scope", complete_scope, 2)):
        for model in (Membership, CorporateGrant):
            observed = [query for query in queries if f"FROM {model.__tablename__}" in query]
            assert len(observed) == expected, (phase, model.__tablename__, len(observed), expected)
        assert not any(f"{CatalogEntry.__tablename__}.name" in query for query in queries)


@pytest.mark.parametrize("assets", [1, 128])
async def test_scope_writer_batches_fresh_memberships_and_identity_paths(pg_assistants, assets):
    service, context, _ = pg_assistants
    scope = await scoped_tree(service)
    first = await service.catalog.get("issuer|admin", "north", scope["asset_ids"][0])
    for index in range(assets - 1):
        row = await service.catalog.create(
            "issuer|admin", "north", kind="dataset", name=f"Dataset {index}", parent_id=first.parent_id
        )
        scope["asset_ids"].append(row.id)
    engine = context.get_bean(DataSourceRegistry).primary.engine.sync_engine
    statements = []

    def capture(connection, cursor, statement, parameters, execution, many):
        if statement.lstrip().upper().startswith(("SELECT", "WITH")):
            statements.append(statement)

    async with primary_authority(read_only=False, fresh=True):
        event.listen(engine, "before_cursor_execute", capture)
        try:
            assert await service.validate_scope("issuer|admin", "north", scope) == scope
        finally:
            event.remove(engine, "before_cursor_execute", capture)
    memberships = [statement for statement in statements if f"FROM {Membership.__tablename__}" in statement]
    assert len(memberships) <= 2, f"Scope repeated membership observations {len(memberships)} times"
    assert len(statements) <= 6, f"Scope of {assets} assets issued {len(statements)} SQL statements"
    assert not any(f"{CatalogEntry.__tablename__}.name" in statement for statement in statements)


@pytest.mark.parametrize(
    "pg_assistants",
    [{"pool": {"size": size, "max-overflow": 0, "timeout": 2}} for size in (1, 5)],
    indirect=True,
)
@pytest.mark.parametrize("assets", [1, 40])
async def test_scope_sql_budget_with_concurrent_readers(pg_assistants, assets):
    service, context, _ = pg_assistants
    scope = await scoped_tree(service)
    first = await service.catalog.get("issuer|admin", "north", scope["asset_ids"][0])
    for index in range(assets - 1):
        row = await service.catalog.create(
            "issuer|admin", "north", kind="dataset", name=f"Dataset {index}", parent_id=first.parent_id
        )
        scope["asset_ids"].append(row.id)
    engine = context.get_bean(DataSourceRegistry).primary.engine
    statements = []

    def capture(connection, cursor, statement, parameters, execution, many):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        assert await service.validate_scope("issuer|admin", "north", scope) == scope
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
    assert len(statements) <= 4, f"Scope of {assets} assets issued {len(statements)} SQL statements"
    async with asyncio.timeout(10):
        results = await asyncio.gather(
            *(service.validate_scope("issuer|admin", "north", scope) for _ in range(5))
        )
    assert results == [scope] * 5
    assert engine.pool.checkedout() == 0


@pytest.mark.parametrize("pg_assistants", [{"pool": {"size": 5, "max-overflow": 0}}], indirect=True)
async def test_fresh_egress_does_not_reuse_populated_policy_observations(pg_assistants):
    service, _, _ = pg_assistants
    scope = await scoped_tree(service)
    async with primary_authority() as outer:
        assert await service.validate_scope("issuer|admin", "north", scope) == scope
        async with TransactionTemplate(
            "primary", propagation=Propagation.REQUIRES_NEW
        ).transaction() as writer:
            assert writer is not None
            await writer.resource.execute(
                update(Membership).where(Membership.id == "admin").values(active=False)
            )
        with pytest.raises(AccessDenied):
            async with primary_authority(fresh=True):
                await service.validate_scope("issuer|admin", "north", scope)
        assert current_unit_of_work("primary") is outer
    with pytest.raises(AccessDenied):
        await service.validate_scope("issuer|admin", "north", scope)
