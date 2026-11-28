# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise the selected workspace route under actual process permissions."""

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_source_migration_postgres import process_role_urls
from test_source_migration_postgres import source_database as source_database

pytestmark = pytest.mark.integration

PROFILE = {"route_revision": 9, "collection_incarnation": "collection-nine"}
MATCH = "SELECT public.koinon_folder_projection_matches(%s,%s,%s)"


def matches(connection, profile, tenant="retained", workspace="workspace"):
    return connection.execute(
        MATCH, (tenant, workspace, Jsonb(profile) if profile is not None else None)
    ).fetchone()[0]


def bind_workspace(admin):
    admin.execute("""
        INSERT INTO lattice_domain_bindings
            (id,tenant_id,catalog_id,workspace_id,domain,entity_kind,native_id,native_workspace_id,
             details_json,created_by,created_at)
        VALUES('binding','retained','workspace','workspace','canon','workspace','native','native',
            '{}','actor',now())
    """)
    admin.execute("""
        INSERT INTO canon_workspaces(id,tenant_id,name,status)
        VALUES('native','retained','Native','active')
    """)


def enroll(admin):
    admin.execute(
        "INSERT INTO canon_revision.projection_routes VALUES('retained','native',9,'collection-nine',true)"
    )


@pytest.fixture
def routes(source_database, tmp_path, monkeypatch):
    target, _, _ = source_database
    with (
        process_role_urls(target, tmp_path, monkeypatch, native_ack=True) as urls,
        psycopg.connect(target.render_as_string(hide_password=False), autocommit=True) as admin,
        psycopg.connect(
            urls["KOINON_DATABASE_URL"].set(drivername="postgresql").render_as_string(hide_password=False)
        ) as api,
    ):
        admin.execute("""
            INSERT INTO public.lattice_catalog
                (id,tenant_id,kind,name,workspace_id,description,status,metadata_json,created_by,updated_by,
                 created_at,updated_at)
            VALUES('workspace','retained','workspace','Documents','workspace','','ready','{}','actor','actor',now(),now())
        """)
        yield admin, api, urls


def test_inspect_uses_the_configured_workspace_and_current_live_route(routes):
    admin, api, _ = routes
    with api.transaction():
        api.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE READ ONLY")
        assert matches(api, None)
        assert not matches(api, PROFILE)
        assert not matches(api, None, tenant="different")
    bind_workspace(admin)
    assert matches(api, None)
    api.commit()
    enroll(admin)
    with api.transaction():
        api.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE READ ONLY")
        assert matches(api, PROFILE)
        assert not matches(api, None)
        assert not matches(api, {**PROFILE, "route_revision": 8})
        assert not matches(api, {**PROFILE, "route_revision": 9.0})
        assert not matches(api, {**PROFILE, "collection_incarnation": "older"})
    admin.execute("UPDATE canon_revision.projection_routes SET enabled=false")
    assert not matches(api, PROFILE)


def test_activation_holds_first_binding_and_enrollment_and_active_route(routes):
    admin, api, _ = routes
    admin.execute("SET lock_timeout = '150ms'")
    with api.transaction():
        assert matches(api, None)
        with pytest.raises(psycopg.errors.LockNotAvailable):
            bind_workspace(admin)
    bind_workspace(admin)
    with api.transaction():
        assert matches(api, None)
        with pytest.raises(psycopg.errors.LockNotAvailable):
            enroll(admin)
    enroll(admin)
    with api.transaction():
        assert matches(api, PROFILE)
        with pytest.raises(psycopg.errors.LockNotAvailable):
            admin.execute("UPDATE canon_revision.projection_routes SET enabled=false")
    admin.execute("UPDATE canon_revision.projection_routes SET enabled=false")
    assert not matches(api, PROFILE)


def test_observation_requires_a_bounded_explicit_projection_identity(routes):
    admin, api, urls = routes
    with psycopg.connect(
        urls["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
        .set(drivername="postgresql")
        .render_as_string(hide_password=False),
        autocommit=True,
    ) as worker:
        statement = """INSERT INTO public.koinon_folder_worker_readiness(instance_id,reason,worker_projection)
            VALUES(gen_random_uuid(),'native_publication_unavailable',%s) RETURNING instance_id"""
        identifier = worker.execute(statement, (Jsonb(PROFILE),)).fetchone()[0]
        assert (
            api.execute(
                "SELECT worker_projection FROM public.koinon_folder_worker_readiness WHERE instance_id=%s",
                (identifier,),
            ).fetchone()[0]
            == PROFILE
        )
        for invalid in (
            {},
            {**PROFILE, "extra": 1},
            {**PROFILE, "route_revision": -1},
            {**PROFILE, "route_revision": "9"},
            {**PROFILE, "collection_incarnation": ""},
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                worker.execute(statement, (Jsonb(invalid),))
    assert not admin.execute(
        "SELECT has_function_privilege('public',"
        "'public.koinon_folder_projection_matches(text,text,jsonb)','EXECUTE')"
    ).fetchone()[0]
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        api.execute("SELECT enabled FROM canon_revision.projection_routes")
    api.rollback()
