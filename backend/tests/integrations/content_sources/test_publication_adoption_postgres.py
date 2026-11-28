# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Legacy folder review follows the immutable producer for the *current* publication."""

import psycopg
import pytest
import test_source_publication_baselines_postgres as publication_fixture
from psycopg import sql
from psycopg.types.json import Json
from test_folder_processing_schema_postgres import accepted_request
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_migration_postgres import load
from test_source_migration_postgres import source_database as source_database
from test_structure_publication_postgres import begin, finalize, prepare, rename

from koinon.integrations.content_sources.mapping_policies import SourcePolicyRepository

pytestmark = pytest.mark.integration


def prior_producer(connection, revision, *, tenant="retained", mapping="mapping", object_id="origin"):
    installed = connection.execute(
        "SELECT to_regprocedure('public.koinon_adoption_producer(text,text,text,text)')"
    ).fetchone()[0]
    assert installed is not None, "the current-publication adoption resolver must be installed"
    return connection.execute(
        "SELECT public.koinon_adoption_producer(%s,%s,%s,%s)", (tenant, mapping, object_id, revision)
    ).fetchone()[0]


async def test_adoption_review_pins_original_producer_after_rename_and_rejects_stale_scope(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        acknowledgment = prepare(connection)
        content_revision = "cpv1:" + acknowledgment
        first = prior_producer(connection, content_revision)
        assert first["attempt_id"] == "attempt"
        assert first["run_id"] == "first"
        assert first["observation_id"] == "observation"
        assert first["policy_id"] == "policy-mapping"
        assert first["generation"] == first["mapping_revision"] == 1
        assert first["acknowledgement_sha256"] == acknowledgment
        assert first["structure_publication_id"] is None
        assert first["processor_revision"] is None
        assert first["retained_version_id"] is None
        assert first["format_observation"] is None
        assert first["same_source_and_destination"] is False
        original_vector = first["effective_vector_sha256"]
        assert len(original_vector) == len(first["descriptor_sha256"]) == 64
        assert first["sha256"] == "d" * 64 and first["size_bytes"] == 7

        proof = begin(connection)
        rename(connection)
        finalize(connection, proof)
        connection.commit()
        latest = prior_producer(connection, proof["effective_revision"])
        assert latest["effective_vector_sha256"] != original_vector
        assert latest == {
            **first,
            "effective_vector_sha256": latest["effective_vector_sha256"],
            "effective_revision": proof["effective_revision"],
            "structure_publication_id": proof["proof_id"],
        }
        assert prior_producer(connection, content_revision) is None
        assert prior_producer(connection, proof["effective_revision"], tenant="another") is None
        assert prior_producer(connection, proof["effective_revision"], mapping="another") is None
        assert prior_producer(connection, proof["effective_revision"], object_id="another") is None


async def test_review_includes_an_excluded_retained_file_with_unknown_processing(
    source_sessions, source_database
):
    sessions, uri = source_sessions
    _, role, _ = source_database
    with psycopg.connect(uri) as connection:
        prepare(connection)
        for table in (
            "koinon_content_original_versions",
            "koinon_content_imported_versions",
            "koinon_content_sync_runs",
            "koinon_content_policies",
            "koinon_content_sync_work",
            "koinon_content_sync_observations",
            "koinon_content_structure_publications",
        ):
            load("deploy/provision_roles.py").grant_table(connection, table, role)
        connection.execute("UPDATE koinon_content_objects SET state='excluded' WHERE id='origin'")
    async with sessions.begin() as session:
        records = SourcePolicyRepository(session=session)
        inspect = getattr(records, "legacy_inputs_need_review", None)
        assert callable(inspect), (
            "upgrade review must inspect retained publications outside the new selection"
        )
        assert await inspect("retained", "issuer|alice", "mapping", limit=1, routes=[], excluded=[])
        assert not await inspect("another", "issuer|alice", "mapping", limit=1, routes=[], excluded=[])
        assert not await inspect("retained", "issuer|bob", "mapping", limit=1, routes=[], excluded=[])


async def test_incomplete_publication_cannot_change_mapping_or_native_identity(
    source_sessions, source_database
):
    _, uri = source_sessions
    _, role, _ = source_database
    with psycopg.connect(uri) as connection:
        acknowledgment = prepare(connection)
        for table in ("koinon_content_original_versions", "koinon_content_imported_versions"):
            load("deploy/provision_roles.py").grant_table(connection, table, role)
        connection.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        assert connection.execute("SELECT current_user").fetchone() == (role,)
        state = """
            SELECT m.schema_version,m.revision,o.published_local_revision,o.published_native_version_id,
                   a.id,v.attempt_id
            FROM koinon_content_mappings m
            JOIN koinon_content_objects o ON o.mapping_id=m.id AND o.tenant_id=m.tenant_id
            JOIN koinon_content_imports a ON a.object_id=o.id AND a.tenant_id=o.tenant_id
            JOIN koinon_content_imported_versions v ON v.attempt_id=a.id AND v.tenant_id=a.tenant_id
            WHERE m.id='mapping'
        """
        before = connection.execute(state).fetchall()
        assert len(before) == 1
        assert before[0][0] == 1 and before[0][2] == "cpv1:" + acknowledgment
        assert before[0][3] and before[0][4:] == ("attempt", "attempt")
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="qualified upgrade"),
            connection.transaction(),
        ):
            connection.execute(
                "UPDATE koinon_content_mappings SET schema_version=2,request_json=%s WHERE id='mapping'",
                (Json(accepted_request()),),
            )
        assert connection.execute(state).fetchall() == before


@pytest.mark.parametrize("version", ["v1", "changed-on-drive"])
async def test_legacy_publication_cannot_be_reserved_as_a_new_folder_producer(
    source_sessions, source_database, version
):
    _, uri = source_sessions
    _, role, _ = source_database
    with psycopg.connect(uri) as connection:
        prepare(connection)
        for table in ("koinon_content_imported_versions", "koinon_content_file_processing_resolutions"):
            load("deploy/provision_roles.py").grant_table(connection, table, role)
        connection.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        assert connection.execute("SELECT current_user").fetchone() == (role,)
        with (
            pytest.raises(
                psycopg.errors.CheckViolation, match="retained legacy publication requires adoption"
            ),
            connection.transaction(),
        ):
            connection.execute(
                """
                INSERT INTO koinon_content_imports
                SELECT (jsonb_populate_record(NULL::koinon_content_imports,to_jsonb(a) ||
                    jsonb_build_object('id','other-attempt','generation',2,'remote_version',%s::text,
                    'processing_resolution_id','next-resolution','committed_at',null,'receipt_json',null))).*
                FROM koinon_content_imports a WHERE a.id='attempt'
            """,
                (version,),
            )
        assert connection.execute("SELECT id FROM koinon_content_imports").fetchall() == [("attempt",)]


@pytest.fixture
def retained_pdf(source_sessions, source_database, monkeypatch, request):
    from functools import partial

    sessions, uri = source_sessions
    _, role, _ = source_database
    next_name = getattr(request, "param", "Renamed")
    processor = "6" * 64
    # Construct genuine historical records with the original run and policy fingerprint populated.
    monkeypatch.setattr(
        publication_fixture,
        "job_and_run",
        partial(publication_fixture.job_and_run, processing_revision=processor),
    )
    seed_policy = publication_fixture.policy

    def policy_with_processor(connection, mapping="mapping", **values):
        values["policy_json"] = {
            **(values.get("policy_json") or {}),
            "request": {
                "connection_id": "connection",
                "drive_id": "drive",
                "root_id": root_id,
                "destination": {"workspace_id": "workspace", "project_id": "project", "parent_id": "folder"},
            },
            "processing_revision": processor,
        }
        return seed_policy(connection, mapping, **values)

    monkeypatch.setattr(publication_fixture, "policy", policy_with_processor)
    with psycopg.connect(uri) as connection:
        root_id = connection.execute(
            "SELECT root_id FROM koinon_content_mappings WHERE id='mapping'"
        ).fetchone()[0]
        observation = {
            "ancestry": [root_id],
            "item": {
                "kind": "file",
                "item_id": "remote-file",
                "version": "v1",
                "parents": [root_id],
                "name": "Report.pdf",
                "mime_type": "application/pdf",
                "scope": {
                    "account": {"provider": "google_drive", "subject": "provider-alice", "tenant_id": None},
                    "drive_id": "drive",
                },
            },
        }
        connection.execute("UPDATE koinon_content_objects SET remote_kind='file' WHERE id='origin'")
        current = {**observation, "item": {**observation["item"], "name": next_name}}
        acknowledgement = prepare(connection, initial=observation, current=current)
        assert prior_producer(connection, "cpv1:" + acknowledgement)["same_source_and_destination"]
        connection.execute(
            "INSERT INTO koinon_content_original_reservations VALUES ('attempt', %s)", ("c" * 64,)
        )
        connection.execute(
            "INSERT INTO koinon_content_original_versions "
            "VALUES ('attempt','store','bucket','key','version-a')"
        )
        for table in (
            "koinon_content_original_versions",
            "koinon_content_imported_versions",
            "koinon_content_sync_runs",
            "koinon_content_policies",
            "koinon_content_sync_work",
            "koinon_content_sync_completion_evidence",
            "koinon_content_sync_observations",
            "koinon_content_structure_publications",
        ):
            load("deploy/provision_roles.py").grant_table(connection, table, role)
    return sessions, uri, {"format": ".pdf", "mode": "document", "processor_revision": processor}, next_name


async def test_review_compares_legacy_fingerprint_with_selected_file_route(retained_pdf):
    sessions, uri, pdf, _ = retained_pdf
    async with sessions.begin() as session:
        inspect = SourcePolicyRepository(session=session).legacy_inputs_need_review

        async def blocked(routes, excluded=()):
            return await inspect(
                "retained", "issuer|alice", "mapping", limit=10, routes=routes, excluded=excluded
            )

        assert not await blocked([pdf])
        assert await blocked([{**pdf, "processor_revision": "f" * 64}])
        assert await blocked([{**pdf, "mode": "dataset"}])
        assert await blocked([{**pdf, "format": ".xlsx"}])
        assert await blocked([pdf], excluded=["remote-file"])

    with psycopg.connect(uri) as connection:
        connection.execute("UPDATE koinon_content_objects SET remote_kind='folder' WHERE id='origin'")
    async with sessions.begin() as session:
        assert await SourcePolicyRepository(session=session).legacy_inputs_need_review(
            "retained", "issuer|alice", "mapping", limit=10, routes=[pdf], excluded=[]
        )


@pytest.mark.parametrize("retained_pdf", ["Renamed.PDF", "Renamed.xlsx"], indirect=True)
async def test_adoption_requires_current_and_producer_names_to_select_the_same_route(retained_pdf):
    import json

    sessions, uri, pdf, current_name = retained_pdf
    with psycopg.connect(uri) as connection:
        operations = [{"catalog_id": "fresh-source", "action": "rename", "fields": {"name": current_name}}]
        proof = begin(connection, json.dumps(operations))
        connection.execute(
            "UPDATE lattice_catalog SET name=%s,updated_by='issuer|alice',updated_at=clock_timestamp() "
            "WHERE id='fresh-source'",
            (current_name,),
        )
        finalize(connection, proof)
        producer = prior_producer(connection, proof["effective_revision"])
        assert producer["attempt_id"] == "attempt" and producer["format_observation"]["name"] == "Report.pdf"
    spreadsheet = {"format": ".xlsx", "mode": "dataset", "processor_revision": "b" * 64}
    async with sessions.begin() as session:
        needs_review = await SourcePolicyRepository(session=session).legacy_inputs_need_review(
            "retained", "issuer|alice", "mapping", limit=10, routes=[pdf, spreadsheet], excluded=[]
        )
        assert needs_review is (current_name == "Renamed.xlsx")


async def test_adoption_lookup_requires_a_provisioned_source_reader(source_sessions, source_database):
    from uuid import uuid4

    _, uri = source_sessions
    _, reader, _ = source_database
    unrelated = "adoption_test_" + uuid4().hex
    signature = "public.koinon_adoption_producer(text,text,text,text)"
    with psycopg.connect(uri) as connection, connection.transaction(force_rollback=True):
        connection.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(unrelated)))

        def may_execute(role):
            return connection.execute(
                "SELECT has_function_privilege(%s, %s, 'EXECUTE')", (role, signature)
            ).fetchone()[0]

        assert not may_execute(unrelated)
        load("deploy/provision_roles.py").grant_table(
            connection, "koinon_content_structure_publications", reader
        )
        assert may_execute(reader)
        assert not may_execute(unrelated)
