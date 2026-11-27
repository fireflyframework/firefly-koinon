# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Canon quote predicates observed under a restricted role in the real native schema."""

from dataclasses import asdict
from hashlib import sha256
from secrets import token_urlsafe
from types import SimpleNamespace

import psycopg
import pytest
from flycanon.models.entities.knowledge_chunk import KnowledgeChunkRow
from flycanon.models.entities.source import SourceRow
from psycopg import sql
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from koinon.answers.release_proof_dtos import MemoryIntegrityPin
from koinon.assistants.memory.mappers import digest
from koinon.catalog.errors import AccessDenied
from koinon.knowledge import source_integrity
from tests.integrations.content_sources.test_source_migration_postgres import load
from tests.integrations.content_sources.test_source_migration_postgres import (
    source_database as source_database,
)


async def test_canon_predicates_recheck_exact_original_in_a_scoped_native_batch(source_database):
    target, role, engine = source_database
    load("deploy/migrate.py").migrate(target.render_as_string(hide_password=False))
    content = "Café, signed proof. Private remainder."
    revision = sha256(content.encode()).hexdigest()
    with engine.begin() as db:
        for name, hash_char in (("doc", "a"), ("other", "b")):
            db.execute(
                SourceRow.__table__.insert().values(
                    id=name,
                    tenant_id="retained",
                    workspace_id="workspace",
                    kind="text",
                    status="ready",
                    content_sha256=hash_char * 64,
                    filename="Privileged name",
                )
            )
        db.execute(
            KnowledgeChunkRow.__table__.insert().values(
                id="chunk",
                tenant_id="retained",
                workspace_id="workspace",
                source_id="doc",
                content=content,
            )
        )
    role_password = token_urlsafe(32)
    with psycopg.connect(target.render_as_string(hide_password=False)) as admin:
        admin.execute(
            sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(role_password))
        )
        for name in ("capture", "compare"):
            signature = f"public.canon_{name}_recorded_predicates(text,text,jsonb)"
            assert admin.execute("SELECT to_regprocedure(%s)", (signature,)).fetchone()[0], (
                "The migration must install the private native occurrence boundary"
            )
            admin.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(sql.SQL(signature), sql.Identifier(role))
            )
        assert not admin.execute(
            "SELECT has_table_privilege(%s,'public.canon_chunks','SELECT')", (role,)
        ).fetchone()[0]
    native = create_async_engine(
        target.set(drivername="postgresql+asyncpg", username=role, password=role_password)
    )
    refs = [
        dict(
            id="chunk-ref",
            title="Private header",
            kind="document",
            asset_id="asset",
            chunk_id="chunk",
            used_revision="chunk-sha256:" + revision,
            quote="Café",
        ),
        dict(
            id="legacy-ref",
            title="Private header",
            kind="document",
            asset_id="asset",
            chunk_id="chunk",
            used_revision="a" * 64,
            quote="Café",
        ),
    ]
    payload = {"source_manifest": {"sources": refs, "complete": True}}
    row = SimpleNamespace(id="result", run_id="run", kind="search", payload=payload)
    pin = MemoryIntegrityPin(
        id=row.id,
        run_id=row.run_id,
        kind=row.kind,
        native_sha256="c" * 64,
        sha256=digest({"kind": row.kind, "payload": payload}),
    )
    first, second = source_integrity.capture_result_occurrences(pin, row)
    try:
        async with native.begin() as session:
            await session.execute(
                text(
                    "SELECT set_config('app.tenant_id','retained',true),"
                    "set_config('app.workspace_id','workspace',true)"
                )
            )
            from koinon.answers.recorded_source_canon import capture_document_predicates as capture
            from koinon.answers.recorded_source_canon import compare_document_predicates as compare

            originals = await capture(
                session, "retained", "workspace", [(first, "doc", "Café"), (second, "doc", "Café")]
            )
            assert all("Private" not in repr(asdict(v)) and "Café" not in repr(asdict(v)) for v in originals)
            observed = await compare(
                session, "retained", "workspace", [(first, "doc"), (second, "doc")], originals
            )
            assert [v.availability for v in observed] == ["available", "available"]
            with pytest.raises(AccessDenied):
                await compare(
                    session, "retained", "workspace", [(first, "other"), (second, "doc")], originals
                )
            with pytest.raises(AccessDenied):
                await capture(session, "retained", "workspace", [(first, "doc", "")])
            with engine.begin() as db:
                db.execute(
                    KnowledgeChunkRow.__table__.update().values(content="Replacement without quotation")
                )
            (changed,) = await compare(session, "retained", "workspace", [(first, "doc")], originals[:1])
            assert (
                changed.availability == "changed" and changed.current_revision != "chunk-sha256:" + revision
            )
            with pytest.raises(AccessDenied):
                await compare(session, "retained", "workspace", [(second, "doc")], originals[1:])
            with engine.begin() as db:
                db.execute(KnowledgeChunkRow.__table__.update().values(content=content))
        async with native.begin() as fresh:
            await fresh.execute(
                text(
                    "SELECT set_config('app.tenant_id','retained',true),"
                    "set_config('app.workspace_id','workspace',true)"
                )
            )
            (restored,) = await compare(fresh, "retained", "workspace", [(first, "doc")], originals[:1])
            assert restored.availability == "available"
            assert restored.epoch > changed.epoch > observed[0].epoch
            with engine.begin() as db:
                db.execute(SourceRow.__table__.update().where(SourceRow.id == "other").values(status="ready"))
            assert (restored,) == await compare(
                fresh, "retained", "workspace", [(first, "doc")], originals[:1]
            )
            with engine.begin() as db:
                db.execute(
                    SourceRow.__table__.update()
                    .where(SourceRow.id == "doc")
                    .values(metadata_json={"_persisted_original": {"sha256": "private metadata"}})
                )
            with pytest.raises(AccessDenied):
                await compare(fresh, "retained", "workspace", [(second, "doc")], originals[1:])
    finally:
        await native.dispose()


def test_predicate_provisioning_preserves_prior_revision_and_separates_deployed_logins(
    source_database, tmp_path, monkeypatch
):
    from alembic import command

    from tests.integrations.content_sources.test_source_migration_postgres import ROOT, process_role_urls

    target, role, engine = source_database
    migrations = load("deploy/migrate.py")
    provisioner = load("deploy/provision_roles.py")
    capture = "public.canon_capture_recorded_predicates(text,text,jsonb)"
    compare = "public.canon_compare_recorded_predicates(text,text,jsonb)"
    publish = "public.koinon_publish_source_originals(text,jsonb,text,text,integer,text,integer)"
    with engine.connect() as connection:
        command.upgrade(
            migrations.history_config("native", ROOT / "deploy/migrations/native_versions", connection),
            "koinon_0079_share_bindings",
        )
        command.upgrade(
            migrations.history_config("canon", ROOT / "packages/canon/migrations/versions", connection),
            "0033_deleted_projection",
        )
        connection.commit()
    with psycopg.connect(target.render_as_string(hide_password=False)) as admin:
        assert all(
            admin.execute("SELECT to_regprocedure(%s)", (sig,)).fetchone() == (None,)
            for sig in (capture, compare, publish)
        )
        provisioner.grant_canon_predicate_role(admin, role, kind="reader", check=True)
    with process_role_urls(target, tmp_path, monkeypatch) as urls:
        provisioner.provision(check=True)
        with psycopg.connect(target.render_as_string(hide_password=False)) as admin:
            tables = admin.execute(
                "SELECT 'canon_revision.document_predicates'::regclass::oid,"
                "'koinon_recorded.memory_source_originals'::regclass::oid"
            ).fetchone()
        for key, url in urls.items():
            writer = key in {"KOINON_ANSWER_PUBLISHER_DATABASE_URL", "KOINON_ANSWER_MAINTENANCE_DATABASE_URL"}
            with psycopg.connect(
                url.set(drivername="postgresql").render_as_string(hide_password=False)
            ) as conn:
                for signature, allowed in (
                    (capture, writer),
                    (compare, writer or key == "KOINON_CANON_DATABASE_URL"),
                    (publish, writer),
                    ("public.canon_recorded_installation()", key == "KOINON_CANON_DATABASE_URL"),
                    (
                        "public.canon_recorded_part_state(text,text,text,text,text,text)",
                        key == "KOINON_CANON_DATABASE_URL",
                    ),
                    (
                        "public.koinon_compare_recorded_part_originals(text,text,jsonb,jsonb)",
                        key == "KOINON_DATABASE_URL",
                    ),
                ):
                    assert conn.execute(
                        "SELECT has_function_privilege(current_user,%s,'EXECUTE'),"
                        "has_function_privilege('public',%s,'EXECUTE')",
                        (signature, signature),
                    ).fetchone() == (allowed, False), (key, signature)
                for table in tables:
                    assert conn.execute(
                        "SELECT has_table_privilege(current_user,%s::oid,'SELECT,INSERT,UPDATE,DELETE')",
                        (table,),
                    ).fetchone() == (False,)

        with psycopg.connect(target.render_as_string(hide_password=False)) as admin:
            original = admin.execute(
                "SELECT installation FROM koinon_recorded.native_targets WHERE logical_name='canon'"
            ).fetchone()[0]
            assert original == admin.execute("SELECT public.canon_recorded_installation()").fetchone()[0]
            admin.execute("UPDATE canon_revision.predicate_store SET installation=gen_random_uuid()")
        for check in (True, False):
            with pytest.raises(RuntimeError, match="registration differs"):
                provisioner.register_colocated_canon(target, urls["KOINON_CANON_DATABASE_URL"], check=check)
        with psycopg.connect(target.render_as_string(hide_password=False)) as admin:
            assert (
                original
                == admin.execute("SELECT installation FROM koinon_recorded.native_targets").fetchone()[0]
            )


async def test_original_target_is_bound_at_insert_and_never_adopted_afterwards(
    source_database, tmp_path, monkeypatch
):
    from koinon.assistants.entities import ToolResult
    from tests.evidence.test_recorded_share_bindings_postgres import deployed, saved_answer, signed

    target, _, engine = source_database
    async with deployed(source_database, tmp_path, monkeypatch) as deployment:
        context = deployment[0]
        request, _ = signed("owner")
        case = await saved_answer(source_database, context, request)
        raw = {
            **case.payload["source_manifest"]["sources"][0],
            "source_version_id": "v",
            "extraction_id": "e",
            "source_part_id": "p",
            "source_part_sha256": "a" * 64,
            "used_revision": "source-part-sha256:" + "a" * 64,
            "recorded_page": 1,
            "page_basis": "recorded_loader",
        }
        payload = {**case.payload, "source_manifest": {"complete": True, "sources": [raw, raw]}}
        with engine.begin() as connection:
            connection.execute(
                ToolResult.__table__.insert().values(
                    id="post-registration", run_id=case.ids["run"], kind="search", payload=payload
                )
            )
            connection.execute(
                ToolResult.__table__.update().where(ToolResult.id == case.ids["pin"]).values(payload=payload)
            )
        with psycopg.connect(target.render_as_string(hide_password=False)) as conn:
            assert not conn.execute(
                "SELECT FROM koinon_recorded.part_targets WHERE result_id=%s", (case.ids["pin"],)
            ).fetchall()
            records = conn.execute(
                "SELECT p.source_ordinal,p.installation=r.installation,p.tenant_id,p.source_id,"
                "p.workspace_id,p.original_hash FROM koinon_recorded.part_targets p "
                "CROSS JOIN koinon_recorded.native_targets r WHERE p.result_id='post-registration' ORDER BY 1"
            ).fetchall()
            assert [v[:3] for v in records] == [(0, True, case.ids["tenant"]), (1, True, case.ids["tenant"])]
            assert all(len(value[-1]) == 64 for value in records) and records[0][-1] != records[1][-1]
        from flycanon.models.entities.source_lineage import (
            source_artifacts,
            source_extractions,
            source_heads,
            source_parts,
            source_versions,
        )

        from koinon.answers.recorded_source_replay import OriginalPartTarget, current_part_stamp

        source, workspace = records[0][3:5]
        scope = dict(tenant_id=case.ids["tenant"], workspace_id=workspace, source_id=source)
        with engine.begin() as connection:
            connection.execute(
                source_artifacts.insert().values(
                    **scope, id="art", role="raw", sha256="a" * 64, bytes=1, object_key="raw"
                )
            )
            connection.execute(
                source_versions.insert().values(
                    **scope, id="v", artifact_id="art", logical_key="doc", operation_id="test-setup"
                )
            )
            connection.execute(
                source_extractions.insert().values(
                    **scope,
                    id="e",
                    version_id="v",
                    purpose="ingestion",
                    normalized_artifact_id="art",
                    implementation={},
                    coverage="complete",
                    projection={},
                )
            )
            connection.execute(
                source_parts.insert().values(
                    **scope,
                    id="p",
                    extraction_id="e",
                    artifact_id="art",
                    kind="chunk",
                    ordinal=1,
                    text="x",
                    sha256="a" * 64,
                    page=1,
                )
            )
            connection.execute(
                source_heads.insert().values(**scope, logical_key="doc", version_id="v", extraction_id="e")
            )
        with psycopg.connect(target.render_as_string(hide_password=False)) as conn:
            physical = conn.execute("SELECT installation FROM koinon_recorded.native_targets").fetchone()[0]
        endpoint = OriginalPartTarget(physical, workspace, source)
        sealed = SimpleNamespace(**raw)
        native = create_async_engine(
            deployment[1]["KOINON_CANON_DATABASE_URL"].set(drivername="postgresql+asyncpg")
        )
        try:
            async with native.begin() as conn:
                await conn.execute(
                    text("SELECT set_config('app.tenant_id',:t,true),set_config('app.workspace_id',:w,true)"),
                    {"t": case.ids["tenant"], "w": workspace},
                )
                before = await current_part_stamp(conn, endpoint, case.ids["tenant"], sealed)
                with pytest.raises(AccessDenied):
                    await current_part_stamp(
                        conn,
                        endpoint,
                        case.ids["tenant"],
                        SimpleNamespace(**{**raw, "source_part_sha256": "f" * 64}),
                    )
                with engine.begin() as connection:
                    selected = SourceRow.__table__.update().where(SourceRow.id == source)
                    connection.execute(selected.values(status="pending"))
                    connection.execute(selected.values(status="ingested"))
                after = await current_part_stamp(conn, endpoint, case.ids["tenant"], sealed)
                assert after[0] > before[0] and after[1] == before[1]
                with pytest.raises(AccessDenied):
                    await current_part_stamp(
                        conn,
                        endpoint,
                        case.ids["tenant"],
                        SimpleNamespace(**{**raw, "source_part_id": "missing"}),
                    )
        finally:
            await native.dispose()
