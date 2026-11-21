# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from corporate_profile_cases import A, B, C, H, S, W
from pyfly.container.scanner import scan_package
from pyfly.context import ApplicationContext
from pyfly.core import Config

from koinon.catalog.entities import Membership, Tenant
from koinon.catalog.repositories import MembershipRepository, TenantRepository
from koinon.catalog.service import CatalogService
from koinon.profiles.service import ProfileService


@pytest.fixture
async def directory(tmp_path, monkeypatch, request):
    if getattr(request, "param", None) == "postgresql":
        specification = importlib.util.spec_from_file_location(
            "corporate_http_fixture", Path(__file__).parents[1] / "web/http_fixtures.py"
        )
        assert specification and specification.loader
        fixture = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(fixture)
        with fixture.postgres_primary(tmp_path, monkeypatch, request.getfixturevalue("record_property")) as (
            url,
            _,
        ):
            async for value in _directory(tmp_path, primary_url=url):
                yield value
    else:
        async for value in _directory(tmp_path):
            yield value


async def _directory(tmp_path, *, primary_url=None):
    from koinon.organization_people.service import OrganizationPeopleService

    context = ApplicationContext(
        Config(
            {
                "pyfly": {
                    "banner": {"mode": "off"},
                    "eda": {"provider": "memory"},
                    "data": {
                        "relational": {
                            "enabled": True,
                            "ddl-auto": "none" if primary_url else "create",
                            "url": primary_url or f"sqlite+aiosqlite:///{tmp_path / 'directory.db'}",
                        }
                    },
                }
            }
        )
    )
    for package in ("koinon.catalog", "koinon.profiles", "koinon.organization_people"):
        scan_package(package, context.container)
    from koinon.corporate_identity.repositories import CorporateProviderRepository

    context.container.register(CorporateProviderRepository)
    await context.start()
    try:
        tenants = context.get_bean(TenantRepository)
        for tenant in ("north", "south"):
            await tenants.save(Tenant(id=tenant, name=tenant))
        memberships = context.get_bean(MembershipRepository)
        for subject, tenant, workspace, role in ((A, "north", None, "admin"), (S, "south", None, "admin")):
            await memberships.save(
                Membership(id=subject, subject=subject, tenant_id=tenant, workspace_id=workspace, role=role)
            )
        catalog = context.get_bean(CatalogService)
        wa = await catalog.create(A, "north", kind="workspace", name="Shared")
        wb = await catalog.create(A, "north", kind="workspace", name="Private")
        for index, (subject, tenant, workspace, role) in enumerate(
            (
                (B, "north", wa.id, "viewer"),
                (C, "north", wa.id, "viewer"),
                (H, "north", wb.id, "viewer"),
                (W, "north", wa.id, "admin"),
                (B, "south", None, "viewer"),
            )
        ):
            await memberships.save(
                Membership(
                    id=f"m-{index}", subject=subject, tenant_id=tenant, workspace_id=workspace, role=role
                )
            )
        profiles = context.get_bean(ProfileService)
        for subject, name in (
            (A, "Administrator"),
            (B, "Member"),
            (C, "Colleague"),
            (H, "Private person"),
            (W, "Workspace admin"),
            (S, "South admin"),
        ):
            await profiles.update(subject, {"display_name": name})
        yield SimpleNamespace(
            service=context.get_bean(OrganizationPeopleService),
            context=context,
            catalog=catalog,
            profiles=profiles,
            memberships=memberships,
            a=wa.id,
            b=wb.id,
        )
    finally:
        await context.stop()


@pytest.fixture
async def corporate(directory):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from koinon.corporate_profiles.projection_repository import CorporatePresentationRepository
    from koinon.corporate_profiles.projector import CorporateProfileProjector
    from koinon.corporate_profiles.refresh import CorporateProfileRefresher
    from koinon.corporate_profiles.repositories import (
        CorporateProfileRepository,
        OrganizationPresentationPreferenceRepository,
    )
    from koinon.corporate_profiles.service import CorporateProfileService

    d = directory
    snapshots = CorporateProfileRepository()
    preferences = OrganizationPresentationPreferenceRepository()
    projector = CorporateProfileProjector(d.catalog, CorporatePresentationRepository())
    # Native repositories resolve the currently bound primary unit of work.
    sync = CorporateProfileService(d.catalog, d.service, projector, snapshots, preferences)
    d.service.presentation = projector
    d.service.corporate_profiles = snapshots
    d.profiles.presentation = projector
    directory_adapter = SimpleNamespace(observe=AsyncMock())
    refresher = CorporateProfileRefresher(
        d.catalog,
        d.service,
        snapshots,
        preferences,
        directory_adapter,
        SimpleNamespace(decrypt=lambda *args: "inert"),
    )
    return SimpleNamespace(
        **vars(d),
        sync=sync,
        projector=projector,
        snapshots=snapshots,
        preferences=preferences,
        refresher=refresher,
        adapter=directory_adapter,
    )
