# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL enforces immutable per-file routing under accepted folder policies."""

import asyncio
from contextlib import ExitStack
from uuid import uuid4

import psycopg
import pytest
import sqlalchemy as sa
from alembic import command
from psycopg import sql
from psycopg.types.json import Json
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_concurrency_postgres import wait_for_blocked_connection
from test_source_migration_postgres import ROOT, load, upgrade_sources
from test_source_migration_postgres import source_database as source_database
from test_sync_schema_postgres import accept_policy, job_and_run, seed_operational_mapping, state

pytestmark = pytest.mark.integration


def accepted_request():
    return {
        "schema_version": 2,
        "source_kind": "folder",
        "processing_policy": {
            "kind": "by_file_type",
            "routing_revision": "a" * 64,
            "processing_revision": "b" * 64,
            "included_formats": [".pdf", ".xlsx"],
            "available_formats": [".pdf", ".xlsx"],
            "processor_revisions": {"document": "c" * 64, "dataset": "d" * 64},
            "routes": [
                {"format": ".pdf", "mode": "document", "processor_revision": "c" * 64},
                {"format": ".xlsx", "mode": "dataset", "processor_revision": "d" * 64},
            ],
            "exports": [
                {
                    "source_mime": "application/vnd.google-apps.document",
                    "export_mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    "format": ".docx",
                    "mode": "document",
                },
                {
                    "source_mime": "application/vnd.google-apps.spreadsheet",
                    "export_mime": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    "format": ".xlsx",
                    "mode": "dataset",
                },
                {
                    "source_mime": "application/vnd.google-apps.presentation",
                    "export_mime": (
                        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
                    ),
                    "format": ".pptx",
                    "mode": "document",
                },
            ],
        },
    }


def folder(connection, request=None):
    request = accepted_request() if request is None else request
    connection.execute(
        "INSERT INTO koinon_content_mappings SELECT "
        "(jsonb_populate_record(NULL::koinon_content_mappings,to_jsonb(m)||%s::jsonb)).* "
        "FROM koinon_content_mappings m WHERE id='mapping'",
        (Json({"id": "folder-map", "root_id": "folder-root", "schema_version": 2, "request_json": request}),),
    )
    connection.execute(
        "INSERT INTO koinon_content_policies "
        "(id,tenant_id,owner,mapping_id,revision,mapping_revision,authority_sha256,"
        "policy_json,policy_sha256,root_ancestry_json,review_id,review_digest,"
        "review_expires_at,created_at,schema_version) VALUES "
        "('policy-folder-map','retained','issuer|alice','folder-map',1,1,%s,%s,%s,"
        "'[\"folder-root\"]','review-folder',%s,now()+interval '1 hour',now(),2)",
        (
            "a" * 64,
            Json(
                {
                    "request": request,
                    "root_kind": "folder",
                    "processing_revision": request["processing_policy"]["processing_revision"],
                }
            ),
            "b" * 64,
            "c" * 64,
        ),
    )
    accept_policy(connection, "folder-map")
    state(connection, "folder-map", enabled=False)
    connection.execute(
        "INSERT INTO koinon_content_objects SELECT "
        "(jsonb_populate_record(NULL::koinon_content_objects,to_jsonb(o)||%s::jsonb)).* "
        "FROM koinon_content_objects o WHERE id='origin'",
        (
            Json(
                {
                    "id": "folder-object",
                    "mapping_id": "folder-map",
                    "remote_kind": "file",
                    "remote_name": "Guide.pdf",
                }
            ),
        ),
    )


def resolution(connection, **overrides):
    values = dict(
        id="resolution",
        tenant_id="retained",
        mapping_id="folder-map",
        object_id="folder-object",
        generation=1,
        policy_id="policy-folder-map",
        policy_revision=1,
        remote_version="v1",
        routing_revision="a" * 64,
        processing_revision="c" * 64,
        resolved_mode="document",
        resolved_format=".pdf",
        export_mime=None,
        resolution_sha256=None,
    )
    values.update(overrides)
    columns = list(values)
    return connection.execute(
        sql.SQL(
            "INSERT INTO koinon_content_file_processing_resolutions ({},created_at) "
            "VALUES ({},now()) RETURNING resolution_sha256"
        ).format(
            sql.SQL(",").join(map(sql.Identifier, columns)),
            sql.SQL(",").join(sql.Placeholder() for _ in columns),
        ),
        list(values.values()),
    ).fetchone()


def work(connection, *, resolution_id="resolution", identifier="folder-work", generation=1):
    connection.execute(
        "INSERT INTO koinon_content_sync_work "
        "(id,tenant_id,mapping_id,object_id,generation,remote_version,event_sha256,status,"
        "processing_resolution_id,created_at,updated_at) "
        "VALUES(%s,'retained','folder-map','folder-object',%s,'v1',%s,'admitted',%s,now(),now())",
        (identifier, generation, "e" * 64, resolution_id),
    )


def attempt(connection, *, resolution_id="resolution"):
    connection.execute(
        "INSERT INTO koinon_content_imports "
        "(id,tenant_id,mapping_id,mapping_revision,object_id,generation,intake_item_id,provider,"
        "external_subject,drive_id,remote_item_id,remote_version,source_id,asset_id,sha256,size_bytes,"
        "processing_resolution_id,created_at) "
        "VALUES('folder-attempt','retained','folder-map',1,'folder-object',1,'item','google_drive',"
        "'provider-alice','drive','remote-file','v1','source','asset',%s,7,%s,now())",
        ("d" * 64, resolution_id),
    )


def baseline(connection, digest, *, evidence_version=2, resolution_id="resolution"):
    connection.execute(
        "INSERT INTO koinon_content_publication_baselines "
        "(attempt_id,tenant_id,workspace_id,project_id,mapping_id,object_id,source_id,asset_id,"
        "producer_kind,evidence_version,processing_resolution_id,resolution_sha256,created_at) "
        "VALUES('folder-attempt','retained','workspace','project','folder-map','folder-object',"
        "'source','asset','initial_document',%s,%s,%s,now())",
        (evidence_version, resolution_id, digest),
    )


def native_version(connection, *, domain="canon"):
    connection.execute(
        "INSERT INTO koinon_content_imported_versions "
        "(attempt_id,tenant_id,source_id,asset_id,domain,native_workspace_id,native_source_id,"
        "native_asset_id,native_version_id,extraction_id,created_at) "
        "VALUES('folder-attempt','retained','source','asset',%s,'native-workspace',"
        "'native-source','native-asset','native-version','extraction',now())",
        (domain,),
    )


def committed_marker(connection, *, domain="canon"):
    receipt = {
        "domain": domain,
        "native_workspace_id": "native-workspace",
        "native_source_id": "native-source",
        "native_asset_id": "native-asset",
        "source_version_id" if domain == "canon" else "file_version_id": "native-version",
        "extraction_id": "extraction",
    }
    connection.execute(
        "UPDATE koinon_content_imports SET receipt_json=%s,committed_at=now() WHERE id='folder-attempt'",
        (Json(receipt),),
    )
    connection.execute(
        "INSERT INTO koinon_content_imported_assets "
        "(asset_id,tenant_id,source_id,initial_attempt_id,created_at) "
        "VALUES('asset','retained','source','folder-attempt',now())"
    )


@pytest.mark.parametrize("domain", ["canon", "structured"])
async def test_native_identity_check_preserves_route_and_receipt_guards(source_sessions, domain):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        resolution(connection)
        work(connection)
        attempt(connection)
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="exact committed receipt"),
            connection.transaction(),
        ):
            native_version(connection)
        committed_marker(connection, domain=domain)
        if domain == "structured":
            with (
                pytest.raises(psycopg.errors.CheckViolation, match="second native identity"),
                connection.transaction(),
            ):
                native_version(connection, domain=domain)
        else:
            native_version(connection)
            assert connection.execute(
                "SELECT domain,native_version_id FROM koinon_content_imported_versions"
            ).fetchone() == ("canon", "native-version")
        # This checks the immediate identity trigger. A full publication still
        # needs its separate deferred acknowledgment conjunction at commit.
        connection.rollback()


async def test_mixed_policy_requires_a_normalized_folder_route_contract(source_sessions):
    _, uri = source_sessions
    with (
        psycopg.connect(uri) as connection,
        pytest.raises(psycopg.errors.CheckViolation, match="folder policy"),
        connection.transaction(),
    ):
        connection.execute(
            "INSERT INTO koinon_content_policies "
            "(id,tenant_id,owner,mapping_id,revision,mapping_revision,authority_sha256,"
            "policy_json,policy_sha256,root_ancestry_json,review_id,review_digest,"
            "review_expires_at,created_at) VALUES "
            "('invalid-folder','retained','issuer|alice','mapping',1,1,%s,%s,%s,"
            "'[\"root\"]','review-invalid',%s,now()+interval '1 hour',now())",
            ("a" * 64, Json({"schema_version": 2, "mode": "document"}), "b" * 64, "c" * 64),
        )


@pytest.mark.parametrize(
    "change",
    [
        "numeric_revision",
        "unrecognized_format",
        "export_extra",
        "route_order",
        "format_order",
        "format_duplicate",
    ],
)
async def test_normalized_policy_rejects_noncanonical_derived_fields(source_sessions, change):
    _, uri = source_sessions
    request = accepted_request()
    processing = request["processing_policy"]
    if change == "numeric_revision":
        processing["routes"][0]["processor_revision"] = int("1" * 64)
        processing["processor_revisions"]["document"] = int("1" * 64)
    elif change == "unrecognized_format":
        processing["available_formats"].append("invalid")
    elif change == "export_extra":
        processing["exports"][0]["unreviewed"] = "extra"
    elif change == "route_order":
        processing["routes"].reverse()
    elif change == "format_order":
        processing["available_formats"].reverse()
    else:
        processing["available_formats"].append(".xlsx")
    with (
        psycopg.connect(uri) as connection,
        pytest.raises(psycopg.errors.CheckViolation, match="folder policy"),
        connection.transaction(),
    ):
        folder(connection, request)


async def test_available_formats_use_lexical_extension_order(source_sessions):
    _, uri = source_sessions
    request = accepted_request()
    request["processing_policy"]["available_formats"] = [".csv", ".csv.gz", ".json", ".pdf", ".xlsx"]
    with psycopg.connect(uri) as connection:
        folder(connection, request)
        assert connection.execute(
            "SELECT schema_version FROM koinon_content_policies WHERE id='policy-folder-map'"
        ).fetchone() == (2,)


@pytest.mark.parametrize("invalid", [17, None, ".PDF", "." + "a" * 128])
async def test_available_format_values_obey_extension_contract(source_sessions, invalid):
    _, uri = source_sessions
    request = accepted_request()
    formats = [*request["processing_policy"]["available_formats"], invalid]
    if isinstance(invalid, str):
        formats.sort()
    request["processing_policy"]["available_formats"] = formats
    with (
        psycopg.connect(uri) as connection,
        pytest.raises(psycopg.errors.CheckViolation, match="folder policy"),
        connection.transaction(),
    ):
        folder(connection, request)


def installed_folder_request():
    from koinon.integrations.content_sources.api_dtos import (
        SourceProcessingLimits,
        SourceProcessingPresentation,
    )
    from koinon.integrations.content_sources.file_processing import (
        accept_folder_processing_policy,
        build_folder_processing_capabilities,
    )
    from koinon.integrations.content_sources.mapping_v2_dtos import FolderProcessingPolicyInput
    from koinon.knowledge.bulk.upload_formats import upload_formats

    formats = upload_formats()
    summaries = [
        SourceProcessingPresentation(
            mode=mode,
            revision=revision * 64,
            available=True,
            formats=sorted(
                {
                    extension
                    for entry in formats
                    if entry.mode == mode and entry.available
                    for extension in entry.extensions
                }
            ),
            limits=SourceProcessingLimits(),
        )
        for mode, revision in (("document", "c"), ("dataset", "d"))
    ]
    capabilities = build_folder_processing_capabilities(formats, summaries)
    policy = accept_folder_processing_policy(
        FolderProcessingPolicyInput(
            kind="by_file_type",
            routing_revision=capabilities.routing_revision,
            included_formats=[route.format for route in capabilities.routes],
        ),
        capabilities,
    )
    assert {".json.zip", ".jsonl"} <= set(policy.available_formats)
    return {**accepted_request(), "processing_policy": policy.model_dump(mode="json")}


async def test_installed_format_policy_uses_python_canonical_order(source_sessions):
    _, uri = source_sessions
    request = installed_folder_request()
    with psycopg.connect(uri) as connection:
        folder(connection, request)
        stored = connection.execute(
            "SELECT policy_json::jsonb->'request'->'processing_policy' "
            "FROM koinon_content_policies WHERE id='policy-folder-map'"
        ).fetchone()[0]
        assert stored == request["processing_policy"]


def test_forward_ordering_fix_preserves_existing_policies(source_database):
    target, _, engine = source_database
    with engine.connect() as connection:
        config = load("deploy/migrate.py").history_config(
            "native", ROOT / "deploy/migrations/native_versions", connection
        )
        command.upgrade(config, "koinon_0065_source_api_family")
        connection.commit()
    request = installed_folder_request()
    with psycopg.connect(target.render_as_string(hide_password=False)) as connection:
        seed_operational_mapping(connection)
        current = connection.execute(
            "SELECT pg_get_functiondef('public.koinon_guard_folder_policy()'::regprocedure)"
        ).fetchone()[0]
        # Historical migrations import this shared helper. Restore the actual
        # former comparator so this upgrade test cannot pass through that import.
        former = current.replace("(r->>'format') COLLATE \"C\"", "r->>'format'").replace(
            "(v #>> '{}') COLLATE \"C\"", "v"
        )
        assert former != current
        connection.execute(former)
        before = {
            table: connection.execute(
                sql.SQL("SELECT to_jsonb(t) FROM {} t ORDER BY id").format(sql.Identifier(table))
            ).fetchall()
            for table in ("koinon_content_mappings", "koinon_content_policies")
        }
        identity = connection.execute(
            "SELECT oid,proowner,proacl FROM pg_proc "
            "WHERE oid='public.koinon_guard_folder_policy()'::regprocedure"
        ).fetchone()
        policy = request["processing_policy"]
        # PostgreSQL's default collation can already agree with the canonical order.
        selected, available = connection.execute(
            "SELECT (SELECT array_agg(v ORDER BY v) FROM unnest(%s::text[]) AS f(v)), "
            "(SELECT jsonb_agg(v ORDER BY v) FROM jsonb_array_elements(%s::jsonb) AS f(v))",
            (policy["included_formats"], Json(policy["available_formats"])),
        ).fetchone()
        if selected == policy["included_formats"] and available == policy["available_formats"]:
            with connection.transaction(force_rollback=True):
                folder(connection, request)
        else:
            with (
                pytest.raises(psycopg.errors.CheckViolation, match="routes must match"),
                connection.transaction(),
            ):
                folder(connection, request)
    upgrade_sources(engine, "koinon_0066_format_ordering")
    with psycopg.connect(target.render_as_string(hide_password=False)) as connection:
        assert (
            connection.execute(
                "SELECT pg_get_functiondef('public.koinon_guard_folder_policy()'::regprocedure)"
            ).fetchone()[0]
            == current
        )
        for table, rows in before.items():
            assert (
                connection.execute(
                    sql.SQL("SELECT to_jsonb(t) FROM {} t ORDER BY id").format(sql.Identifier(table))
                ).fetchall()
                == rows
            )
        assert (
            connection.execute(
                "SELECT oid,proowner,proacl FROM pg_proc "
                "WHERE oid='public.koinon_guard_folder_policy()'::regprocedure"
            ).fetchone()
            == identity
        )
        folder(connection, request)
        assert (
            connection.execute(
                "SELECT policy_json::jsonb->'request'->'processing_policy' "
                "FROM koinon_content_policies WHERE id='policy-folder-map'"
            ).fetchone()[0]
            == request["processing_policy"]
        )


def test_forward_native_guard_fix_preserves_rows_and_function_identity(source_database):
    target, _, engine = source_database
    with engine.connect() as connection:
        config = load("deploy/migrate.py").history_config(
            "native", ROOT / "deploy/migrations/native_versions", connection
        )
        command.upgrade(config, "koinon_0066_format_ordering")
        connection.commit()
    with psycopg.connect(target.render_as_string(hide_password=False)) as connection:
        seed_operational_mapping(connection)
        folder(connection)
        current = connection.execute(
            "SELECT pg_get_functiondef('public.koinon_guard_processing_native_identity()'::regprocedure)"
        ).fetchone()[0]
        # Reinstall the original function because historical migrations import
        # the current helper, which would otherwise conceal the upgrade defect.
        former = current.replace("prior_import", "old")
        connection.execute(former)
        tables = ("koinon_content_mappings", "koinon_content_policies", "koinon_content_sync_states")
        before = {
            table: connection.execute(
                sql.SQL("SELECT to_jsonb(t) FROM {} t ORDER BY to_jsonb(t)::text").format(
                    sql.Identifier(table)
                )
            ).fetchall()
            for table in tables
        }
        identity = connection.execute(
            "SELECT oid,proowner,proacl FROM pg_proc "
            "WHERE oid='public.koinon_guard_processing_native_identity()'::regprocedure"
        ).fetchone()
        trigger = connection.execute(
            "SELECT oid,tgfoid FROM pg_trigger WHERE tgname='guard_native_processing' "
            "AND tgrelid='public.koinon_content_imported_versions'::regclass"
        ).fetchone()
    upgrade_sources(engine, "koinon_0067_native_guard")
    with psycopg.connect(target.render_as_string(hide_password=False)) as connection:
        assert connection.execute("SELECT version_num FROM koinon_native_version").fetchone() == (
            "koinon_0067_native_guard",
        )
        assert (
            connection.execute(
                "SELECT pg_get_functiondef('public.koinon_guard_processing_native_identity()'::regprocedure)"
            ).fetchone()[0]
            == current
        )
        assert (
            connection.execute(
                "SELECT oid,proowner,proacl FROM pg_proc "
                "WHERE oid='public.koinon_guard_processing_native_identity()'::regprocedure"
            ).fetchone()
            == identity
        )
        assert (
            connection.execute(
                "SELECT oid,tgfoid FROM pg_trigger WHERE tgname='guard_native_processing' "
                "AND tgrelid='public.koinon_content_imported_versions'::regclass"
            ).fetchone()
            == trigger
        )
        for table, rows in before.items():
            assert (
                connection.execute(
                    sql.SQL("SELECT to_jsonb(t) FROM {} t ORDER BY to_jsonb(t)::text").format(
                        sql.Identifier(table)
                    )
                ).fetchall()
                == rows
            )


async def test_resolution_replay_and_history_survive_later_generations(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        digest = resolution(connection)[0]
        assert len(digest) == 64
        work(connection)
        assert resolution(connection) is None
        with pytest.raises(psycopg.errors.CheckViolation, match="replay conflict"), connection.transaction():
            resolution(
                connection, resolved_mode="dataset", resolved_format=".xlsx", processing_revision="d" * 64
            )
        connection.execute("UPDATE koinon_content_objects SET generation=2 WHERE id='folder-object'")
        assert connection.execute(
            "SELECT generation,resolution_sha256 FROM koinon_content_file_processing_resolutions"
        ).fetchone() == (1, digest)
        assert connection.execute(
            "SELECT generation,processing_resolution_id FROM koinon_content_sync_work"
        ).fetchone() == (1, "resolution")


async def test_owner_cannot_rewrite_an_admitted_resolution(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        resolution(connection)
        with pytest.raises(psycopg.errors.CheckViolation, match="append-only"), connection.transaction():
            connection.execute(
                "UPDATE koinon_content_file_processing_resolutions SET resolved_mode='dataset'"
            )


async def test_mapping_schema_cannot_change_without_a_qualified_upgrade(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="qualified upgrade"),
            connection.transaction(),
        ):
            connection.execute(
                "UPDATE koinon_content_mappings SET schema_version=1,request_json='{}' WHERE id='folder-map'"
            )


@pytest.mark.parametrize(
    "forged",
    [
        {"policy_revision": 2},
        {"object_id": "origin"},
        {"tenant_id": "foreign"},
        {"generation": 2},
        {"remote_version": "v2"},
        {"routing_revision": "f" * 64},
        {"resolved_mode": "dataset"},
        {"processing_revision": "d" * 64},
        {"resolved_format": ".txt"},
        {"export_mime": "application/pdf"},
        {"resolution_sha256": "f" * 64},
    ],
)
async def test_forged_resolution_is_rejected_even_without_a_supplied_digest(source_sessions, forged):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        with pytest.raises(psycopg.errors.CheckViolation), connection.transaction():
            resolution(connection, **forged)
        assert connection.execute(
            "SELECT count(*) FROM koinon_content_file_processing_resolutions"
        ).fetchone() == (0,)


async def test_admitted_work_cannot_omit_or_swap_processing_resolution(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        resolution(connection)
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="requires processing resolution"),
            connection.transaction(),
        ):
            work(connection, resolution_id=None)
        work(connection)
        with pytest.raises(psycopg.errors.CheckViolation, match="immutable"), connection.transaction():
            connection.execute("UPDATE koinon_content_sync_work SET processing_resolution_id=NULL")


async def test_excluded_work_cannot_be_promoted_without_a_resolution(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        connection.execute(
            "INSERT INTO koinon_content_sync_work "
            "(id,tenant_id,mapping_id,object_id,generation,remote_version,event_sha256,status,"
            "created_at,updated_at) "
            "VALUES('skipped-work','retained','folder-map','folder-object',1,'v1',%s,'skipped',now(),now())",
            ("e" * 64,),
        )
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="requires processing resolution"),
            connection.transaction(),
        ):
            connection.execute(
                "UPDATE koinon_content_sync_work SET status='admitted' WHERE id='skipped-work'"
            )


async def assert_initial_work_attempt_resolution_agrees(source_sessions, role=None):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        resolution(connection)
        attempt(connection)
        if role is not None:
            grants = load("deploy/provision_roles.py")
            for table in (
                "koinon_content_sync_work",
                "koinon_content_imports",
                "koinon_content_policies",
                "koinon_content_file_processing_resolutions",
            ):
                grants.grant_table(connection, table, role)
            connection.commit()
            connection.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="work and attempt processing resolution"),
            connection.transaction(),
        ):
            connection.execute(
                "INSERT INTO koinon_content_sync_work "
                "(id,tenant_id,mapping_id,object_id,generation,remote_version,event_sha256,status,"
                "attempt_id,created_at,updated_at) "
                "VALUES('skipped-work','retained','folder-map','folder-object',1,'v1',%s,"
                "'skipped','folder-attempt',now(),now())",
                ("e" * 64,),
            )
        assert connection.execute("SELECT count(*) FROM koinon_content_sync_work").fetchone() == (0,)


@pytest.mark.parametrize("actor", ["owner", "runtime"])
async def test_initial_work_cannot_disagree_with_attempt_resolution(source_sessions, source_database, actor):
    await assert_initial_work_attempt_resolution_agrees(
        source_sessions, source_database[1] if actor == "runtime" else None
    )


async def test_attempt_and_publication_require_the_exact_route(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        digest = resolution(connection)[0]
        work(connection)
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="requires processing resolution"),
            connection.transaction(),
        ):
            attempt(connection, resolution_id=None)
        attempt(connection)
        connection.execute("UPDATE koinon_content_sync_work SET attempt_id='folder-attempt'")
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="processing resolution evidence"),
            connection.transaction(),
        ):
            baseline(connection, None, evidence_version=1, resolution_id=None)
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="processing resolution evidence"),
            connection.transaction(),
        ):
            baseline(connection, "f" * 64)
        baseline(connection, digest)
        assert connection.execute(
            "SELECT evidence_version,processing_resolution_id,resolution_sha256 "
            "FROM koinon_content_publication_baselines"
        ).fetchone() == (2, "resolution", digest)


async def test_resolution_mode_cannot_be_swapped_at_native_intake(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        resolution(connection, resolved_mode="dataset", resolved_format=".xlsx", processing_revision="d" * 64)
        with (
            pytest.raises(psycopg.errors.CheckViolation, match="native producer differs"),
            connection.transaction(),
        ):
            attempt(connection)
        assert connection.execute(
            "SELECT count(*) FROM koinon_content_imports WHERE mapping_id='folder-map'"
        ).fetchone() == (0,)


async def test_run_and_completion_cannot_downgrade_folder_evidence(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        digest = resolution(connection)[0]
        work(connection)
        with pytest.raises(psycopg.errors.CheckViolation, match="exact processing"), connection.transaction():
            job_and_run(connection, "bad-folder-run", mapping="folder-map", processing_revision="c" * 64)
        job_and_run(connection, "folder-run", mapping="folder-map", processing_revision="b" * 64)
        connection.execute(
            "INSERT INTO koinon_content_sync_observations "
            "(id,tenant_id,mapping_id,run_id,page_sequence,item_sequence,object_id,generation,remote_version,"
            "event_json,event_sha256,work_id,observed_at) VALUES "
            "('folder-observation','retained','folder-map','folder-run',1,0,'folder-object',1,'v1','{}',%s,'folder-work',now())",
            ("e" * 64,),
        )
        connection.execute("UPDATE koinon_content_sync_runs SET page_sequence=1 WHERE id='folder-run'")
        for version, route, proof in (
            (1, None, None),
            (2, None, None),
            (2, "resolution", "f" * 64),
            (2, "resolution", digest),
        ):
            with pytest.raises(psycopg.errors.CheckViolation), connection.transaction():
                connection.execute(
                    "INSERT INTO koinon_content_sync_completion_evidence "
                    "(tenant_id,mapping_id,run_id,work_id,object_id,generation,outcome,changed,"
                    "evidence_version,processing_resolution_id,resolution_sha256) VALUES "
                    "('retained','folder-map','folder-run','folder-work','folder-object',1,'unchanged',false,%s,%s,%s)",
                    (version, route, proof),
                )
        assert digest and connection.execute(
            "SELECT count(*) FROM koinon_content_sync_completion_evidence"
        ).fetchone() == (0,)


async def test_runtime_cannot_rewrite_or_destroy_resolution_and_accepted_policy(
    source_sessions, source_database
):
    _, uri = source_sessions
    _, role, _ = source_database
    grants = load("deploy/provision_roles.py")
    with psycopg.connect(uri) as owner:
        folder(owner)
        resolution(owner)
        for table in (
            "koinon_content_file_processing_resolutions",
            "koinon_content_policies",
            "koinon_content_policy_operations",
        ):
            grants.grant_table(owner, table, role)
        owner.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
        for query in (
            "UPDATE koinon_content_file_processing_resolutions SET resolved_mode='dataset'",
            "DELETE FROM koinon_content_file_processing_resolutions",
            "TRUNCATE koinon_content_file_processing_resolutions",
            "UPDATE koinon_content_policies SET policy_json='{}'",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), owner.transaction():
                owner.execute(query)
        with pytest.raises(psycopg.errors.CheckViolation, match="immutable"), owner.transaction():
            owner.execute("UPDATE koinon_content_policies SET accepted_at=accepted_at+interval '1 second'")
        assert owner.execute(
            "SELECT resolved_mode FROM koinon_content_file_processing_resolutions"
        ).fetchone() == ("document",)


def test_forward_upgrade_keeps_0063_policies_runs_and_unknowns(source_database):
    target, _, engine = source_database
    with engine.connect() as connection:
        config = load("deploy/migrate.py").history_config(
            "native", ROOT / "deploy/migrations/native_versions", connection
        )
        command.upgrade(config, "koinon_0063_sync_operational")
        connection.commit()
    with psycopg.connect(target.render_as_string(hide_password=False)) as connection:
        seed_operational_mapping(connection)
        job_and_run(connection, "legacy-run")
        connection.execute("UPDATE koinon_content_sync_runs SET status='succeeded',finished_at=now()")
        before = {
            table: connection.execute(
                sql.SQL("SELECT to_jsonb(t) FROM {} t").format(sql.Identifier(table))
            ).fetchall()
            for table in ("koinon_content_mappings", "koinon_content_policies", "koinon_content_sync_runs")
        }
        policy_bytes = connection.execute("SELECT policy_json::text FROM koinon_content_policies").fetchall()
        receipt_bytes = connection.execute(
            "SELECT result_json::text FROM koinon_content_policy_operations"
        ).fetchall()
    upgrade_sources(engine)
    with psycopg.connect(target.render_as_string(hide_password=False)) as connection:
        for table, rows in before.items():
            after = connection.execute(
                sql.SQL("SELECT to_jsonb(t) FROM {} t").format(sql.Identifier(table))
            ).fetchall()
            assert [{key: row[0][key] for key in old[0]} for row, old in zip(after, rows, strict=True)] == [
                row[0] for row in rows
            ]
        assert connection.execute("SELECT schema_version FROM koinon_content_mappings").fetchone() == (1,)
        assert connection.execute(
            "SELECT processing_revision,completion_evidence_version FROM koinon_content_sync_runs"
        ).fetchone() == (None, None)
        assert connection.execute(
            "SELECT count(*) FROM koinon_content_file_processing_resolutions"
        ).fetchone() == (0,)
        assert (
            connection.execute("SELECT policy_json::text FROM koinon_content_policies").fetchall()
            == policy_bytes
        )
        assert (
            connection.execute("SELECT result_json::text FROM koinon_content_policy_operations").fetchall()
            == receipt_bytes
        )


async def test_opposing_admissions_serialize_and_replay_one_resolution(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
    with psycopg.connect(uri) as first:
        digest = resolution(first)
        assert digest and len(digest[0]) == 64

        async def contender():
            def insert():
                with psycopg.connect(uri, application_name="folder-resolution-contender") as connection:
                    return resolution(connection)

            return await asyncio.to_thread(insert)

        pending = asyncio.create_task(contender())
        try:
            await wait_for_blocked_connection(uri, "folder-resolution-contender")
            assert not pending.done()
            first.commit()
            assert await pending is None
        finally:
            first.rollback()
            if not pending.done():
                await pending
    with psycopg.connect(uri) as connection:
        assert resolution(connection) is None
        assert connection.execute(
            "SELECT count(*) FROM koinon_content_file_processing_resolutions"
        ).fetchone() == (1,)


def test_fresh_metadata_and_migrated_schema_share_route_contract(source_database):
    from pyfly.data.relational.sqlalchemy import Base

    from koinon.integrations.content_sources.import_entities import SourceImportAttempt
    from koinon.integrations.content_sources.mapping_entities import SourceMapping
    from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline
    from koinon.integrations.content_sources.structure_publication_guards import PARTICIPANTS
    from koinon.integrations.content_sources.sync_entities import (
        SourceFileProcessingResolution,
        SourceMappingPolicy,
        SourceSyncCompletionEvidence,
        SourceSyncWork,
    )

    target, _, migrated = source_database
    upgrade_sources(migrated)
    name = "source_folder_metadata_" + uuid4().hex[:12]
    with (
        psycopg.connect(target.render_as_string(hide_password=False), autocommit=True) as owner,
        ExitStack() as cleanup,
    ):
        owner.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(name))
        )
        cleanup.callback(owner.execute, sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
        fresh = sa.create_engine(target.set(database=name, drivername="postgresql+psycopg"))
        cleanup.callback(fresh.dispose)
        selected = {
            table
            for name, table in Base.metadata.tables.items()
            if name.startswith(("koinon_content_", "koinon_catalog_history_")) or name in PARTICIPANTS
        }
        pending = list(selected)
        while pending:
            for key in pending.pop().foreign_keys:
                table = key.column.table
                if table not in selected:
                    selected.add(table)
                    pending.append(table)
        Base.metadata.create_all(fresh, tables=list(selected))
        native_guard_definitions = []
        for engine in (migrated, fresh):
            inspector = sa.inspect(engine)
            for entity in (
                SourceMapping,
                SourceMappingPolicy,
                SourceFileProcessingResolution,
                SourceImportAttempt,
                SourceSyncWork,
                SourcePublicationBaseline,
                SourceSyncCompletionEvidence,
            ):
                actual = {column["name"]: column for column in inspector.get_columns(entity.__tablename__)}
                assert set(actual) == set(entity.__table__.columns.keys())
                assert all(
                    actual[column.name]["nullable"] == column.nullable for column in entity.__table__.columns
                )
                actual_fk = {
                    tuple(fk["constrained_columns"])
                    for fk in inspector.get_foreign_keys(entity.__tablename__)
                }
                assert {tuple(fk.column_keys) for fk in entity.__table__.foreign_key_constraints} <= actual_fk
            with engine.connect() as connection:
                assert connection.exec_driver_sql(
                    "SELECT to_regprocedure('public.koinon_guard_file_resolution()')"
                ).scalar_one()
                assert connection.exec_driver_sql(
                    "SELECT to_regprocedure('public.koinon_guard_processing_completion()')"
                ).scalar_one()
                native_guard_definitions.append(
                    connection.exec_driver_sql(
                        "SELECT pg_get_functiondef("
                        "'public.koinon_guard_processing_native_identity()'::regprocedure)"
                    ).scalar_one()
                )
            with psycopg.connect(
                engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
            ) as connection:
                connection.execute(
                    "INSERT INTO lattice_tenants(id,name,created_at) VALUES('retained','Retained',now()) "
                    "ON CONFLICT (id) DO NOTHING"
                )
                seed_operational_mapping(connection)
                request = installed_folder_request()
                folder(connection, request)
                assert (
                    connection.execute(
                        "SELECT policy_json::jsonb->'request'->'processing_policy' "
                        "FROM koinon_content_policies WHERE id='policy-folder-map'"
                    ).fetchone()[0]
                    == request["processing_policy"]
                )
        assert native_guard_definitions[0] == native_guard_definitions[1]


async def test_resolution_and_owner_schema_queries_use_indexes(source_sessions, record_property):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        folder(connection)
        connection.execute("""
            INSERT INTO koinon_content_objects
              (id,tenant_id,mapping_id,item_id,generation,mapping_revision,remote_version,remote_name,remote_kind,state,updated_at)
            SELECT 'object-'||n,'retained','folder-map','file-'||n,1,1,'v1','Guide.pdf','file','pending',now()
            FROM generate_series(1,10000) n
        """)
        connection.execute("""
            INSERT INTO koinon_content_file_processing_resolutions
              (id,tenant_id,mapping_id,object_id,generation,policy_id,policy_revision,remote_version,
               routing_revision,processing_revision,resolved_mode,resolved_format,created_at)
            SELECT 'resolution-'||n,'retained','folder-map','object-'||n,1,'policy-folder-map',1,'v1',
              repeat('a',64),repeat('c',64),'document','.pdf',now() FROM generate_series(1,10000) n
        """)
        connection.execute("ANALYZE koinon_content_file_processing_resolutions")
        plan = connection.execute(
            "EXPLAIN (ANALYZE,FORMAT JSON) SELECT id FROM koinon_content_file_processing_resolutions "
            "WHERE tenant_id='retained' AND mapping_id='folder-map' "
            "AND object_id='object-9999' AND generation=1"
        ).fetchone()[0]
        record_property("resolution_lookup_plan", str(plan))
        assert plan[0]["Plan"]["Node Type"] in ("Index Scan", "Index Only Scan")
        assert plan[0]["Plan"]["Actual Rows"] == 1
        connection.execute("""
            INSERT INTO koinon_content_connections SELECT
              (jsonb_populate_record(NULL::koinon_content_connections,to_jsonb(c)||
                jsonb_build_object('id','connection-'||n,'owner','owner-'||n))).*
            FROM koinon_content_connections c CROSS JOIN generate_series(1,10000) n WHERE c.id='connection'
        """)
        connection.execute("""
            INSERT INTO koinon_content_mappings SELECT
              (jsonb_populate_record(NULL::koinon_content_mappings,to_jsonb(m)||
                jsonb_build_object('id','mapping-'||n,'owner','owner-'||n,'connection_id','connection-'||n))).*
            FROM koinon_content_mappings m CROSS JOIN generate_series(1,10000) n WHERE m.id='folder-map'
        """)
        connection.execute("ANALYZE koinon_content_mappings")
        owner_plan = connection.execute(
            "EXPLAIN (ANALYZE,FORMAT JSON) SELECT 1 FROM koinon_content_mappings "
            "WHERE tenant_id='retained' AND owner='owner-9999' AND schema_version=2 LIMIT 1"
        ).fetchone()[0]
        record_property("owner_schema_plan", str(owner_plan))
        assert owner_plan[0]["Plan"]["Plans"][0]["Node Type"] in ("Index Scan", "Index Only Scan")
        assert owner_plan[0]["Plan"]["Actual Rows"] == 1


@pytest.mark.parametrize(
    "function,behavior",
    [
        ("koinon_guard_folder_policy", test_mixed_policy_requires_a_normalized_folder_route_contract),
        ("koinon_guard_folder_mapping", test_mapping_schema_cannot_change_without_a_qualified_upgrade),
        ("koinon_guard_processing_link", test_excluded_work_cannot_be_promoted_without_a_resolution),
        ("koinon_guard_processing_link", assert_initial_work_attempt_resolution_agrees),
        ("koinon_guard_processing_publication", test_attempt_and_publication_require_the_exact_route),
        ("koinon_guard_processing_completion", test_run_and_completion_cannot_downgrade_folder_evidence),
    ],
)
async def test_folder_behavior_detects_removed_guard(source_sessions, function, behavior):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        assert connection.execute("SELECT current_database()").fetchone()[0].startswith("source_schema_")
        connection.execute(
            sql.SQL(
                "CREATE OR REPLACE FUNCTION public.{}() RETURNS trigger LANGUAGE plpgsql AS "
                "$$ BEGIN RETURN NEW; END $$"
            ).format(sql.Identifier(function))
        )
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        await behavior(source_sessions)


async def test_route_validation_detects_removed_membership_check(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        assert connection.execute("SELECT current_database()").fetchone()[0].startswith("source_schema_")
        original = connection.execute(
            "SELECT pg_get_functiondef('public.koinon_guard_file_resolution()'::regprocedure)"
        ).fetchone()[0]
        clause = (
            "RAISE EXCEPTION 'file processing resolution must bind the current accepted route' "
            "USING ERRCODE='23514';"
        )
        assert original.count(clause) == 1
        connection.execute(original.replace(clause, "NULL;", 1))
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        await test_forged_resolution_is_rejected_even_without_a_supplied_digest(
            source_sessions, {"resolved_mode": "dataset"}
        )


async def test_resolution_retention_detects_removed_immutability_check(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        assert connection.execute("SELECT current_database()").fetchone()[0].startswith("source_schema_")
        original = connection.execute(
            "SELECT pg_get_functiondef('public.koinon_guard_file_resolution()'::regprocedure)"
        ).fetchone()[0]
        clause = "RAISE EXCEPTION 'file processing resolution is append-only' USING ERRCODE='23514';"
        assert original.count(clause) == 1
        connection.execute(original.replace(clause, "RETURN NEW;", 1))
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        await test_owner_cannot_rewrite_an_admitted_resolution(source_sessions)
