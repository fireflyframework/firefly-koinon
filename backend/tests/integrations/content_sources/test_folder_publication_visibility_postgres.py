# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Current folder publication facts returned to the authenticated mapping owner."""

import psycopg
import pytest
from test_source_concurrency_postgres import OWNER
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_migration_postgres import process_role_urls
from test_source_migration_postgres import source_database as source_database
from test_structure_publication_postgres import begin, finalize, prepare, rename

pytestmark = pytest.mark.integration
STATUS = "SELECT * FROM public.koinon_folder_publication_status(%s,%s,%s,%s)"
SIGNATURE = "public.koinon_folder_publication_status(text,text,text,text)"


def publication(connection, *, owner=OWNER, tenant="retained", mapping="mapping", origin="origin"):
    return connection.execute(STATUS, (tenant, mapping, origin, owner)).fetchall()


@pytest.fixture
async def history(source_sessions, source_database, tmp_path, monkeypatch):
    target, _, _ = source_database
    _, uri = source_sessions
    with (
        process_role_urls(target, tmp_path, monkeypatch, native_ack=True) as urls,
        psycopg.connect(uri) as admin,
        psycopg.connect(
            urls["KOINON_DATABASE_URL"].set(drivername="postgresql").render_as_string(hide_password=False)
        ) as api,
    ):
        yield admin, api, urls


@pytest.mark.parametrize("dataset_count", [None, 1])
async def test_only_acknowledged_current_publication_is_visible_to_its_owner(history, dataset_count):
    admin, api, urls = history
    assert publication(api) == []
    api.commit()
    prepare(admin, dataset_count=dataset_count)
    admin.commit()
    when = admin.execute("SELECT committed_at FROM koinon_content_imports WHERE id='attempt'").fetchone()[0]
    with api.transaction():
        api.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE READ ONLY")
        assert publication(api) == [("v1", when, True)]
        assert publication(api, owner="issuer|other") == []
        assert publication(api, tenant="other") == []
        assert publication(api, mapping="other") == []
        assert publication(api, origin="other") == []
    assert not admin.execute(
        "SELECT has_function_privilege('public',%s,'EXECUTE') OR has_function_privilege(%s,%s,'EXECUTE')",
        (SIGNATURE, urls["KOINON_ANSWER_PUBLISHER_DATABASE_URL"].username, SIGNATURE),
    ).fetchone()[0]
    proof = begin(admin)
    rename(admin)
    assert finalize(admin, proof) == proof
    admin.commit()
    assert publication(api) == [("v1", when, True)]
    api.commit()
    admin.execute("UPDATE lattice_catalog SET status='archived' WHERE id='fresh-asset'")
    admin.commit()
    assert publication(api) == [("v1", when, False)]
    api.commit()
    admin.execute("UPDATE lattice_catalog SET status='ready' WHERE id='fresh-asset'")
    admin.commit()
    assert publication(api) == [("v1", when, True)]
    api.commit()
    if dataset_count is None:
        admin.execute("""
            UPDATE lattice_domain_bindings SET details_json =
                (details_json::jsonb || '{"source_version_id":"later-version"}'::jsonb)
            WHERE catalog_id='fresh-asset' AND domain='canon'
        """)
    else:
        admin.execute("""
            UPDATE lattice_domain_bindings SET details_json =
                (details_json::jsonb || '{"snapshot_id":"later-snapshot"}'::jsonb)
            WHERE domain='structured' AND details_json::jsonb ? 'snapshot_id'
        """)
    admin.commit()
    assert publication(api) == [("v1", when, False)]


async def test_enrolled_workspace_rejects_a_published_native_receipt_without_its_generation(history):
    admin, api, _ = history
    prepare(admin)
    admin.commit()
    before = publication(api)
    assert len(before) == 1 and before[0][2]
    api.commit()
    admin.execute("""
        INSERT INTO canon_revision.projection_routes
            (tenant_id,workspace_id,route_revision,collection_incarnation,enabled)
        VALUES ('retained','native-space',1,'primary-collection',true)
    """)
    admin.commit()
    with api.transaction():
        api.execute("SET TRANSACTION READ ONLY")
        assert publication(api) == [(before[0][0], before[0][1], False)]
    admin.execute("UPDATE canon_revision.projection_routes SET enabled=false WHERE tenant_id='retained'")
    admin.commit()
    assert publication(api) == [(before[0][0], before[0][1], False)]
