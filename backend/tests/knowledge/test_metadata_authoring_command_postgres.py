# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Private Structured request persistence and replay with real database grants."""

import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from time import monotonic
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from psycopg.types.json import Jsonb

pytestmark = pytest.mark.integration
_source = importlib.util.spec_from_file_location(
    "ledger_schema_tests", Path(__file__).with_name("test_metadata_provenance_schema.py")
)
ledger = importlib.util.module_from_spec(_source)
_source.loader.exec_module(ledger)
source_database = ledger.source_database


def migrate(engine, revision):
    with engine.connect() as connection:
        config = ledger._fixture.load("deploy/migrate.py").history_config(
            "structured", ledger.ROOT / "packages/structured/migrations/versions", connection
        )
        command.upgrade(config, revision)
        connection.commit()


@pytest.fixture
def database(source_database, tmp_path, monkeypatch):
    target, _, engine = source_database
    migrate(engine, "0031_folder_generations")
    uri = target.set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(uri) as owner:
        entity, workspace = ledger.glossary(owner)
        origin = ledger.provenance(owner, entity, workspace)
    migrate(engine, "head")
    with ledger._fixture.process_role_urls(target, tmp_path, monkeypatch) as urls:
        ledger._fixture.load("deploy/provision_roles.py").provision(check=True)
        runtime = urls["KOINON_STRUCTURED_DATABASE_URL"].set(drivername="postgresql")
        with psycopg.connect(runtime.render_as_string(hide_password=False), autocommit=True) as connection:
            connection.execute(
                "SELECT set_config('app.tenant_id','tenant',false),set_config('app.workspace_id',%s,false)",
                (str(workspace),),
            )
            for name, url in urls.items():
                allowed = name == "KOINON_STRUCTURED_DATABASE_URL"
                assert connection.execute(
                    "SELECT has_function_privilege(%s, 'public.koinon_delete_metadata(jsonb)', 'EXECUTE'),"
                    "has_table_privilege(%s, 'public.flyquery_metadata_delete_receipts', 'SELECT')",
                    (url.username, url.username),
                ).fetchone() == (allowed, allowed)
            yield connection, workspace, entity, origin


def descriptor(workspace, **member):
    return {
        "schema": "koinon.structured-metadata-request.v1",
        "tenant": "tenant",
        "workspace": str(workspace),
        "actor": "reader",
        "producer": "manual",
        "operation": str(uuid4()),
        "members": [
            dict(
                kind="glossary",
                action="create",
                target=None,
                prior_provenance=None,
                prior_revision=None,
                changes={},
            )
            | member
        ],
        "manifest": {
            "schema": "koinon.structured-metadata-provenance.v1",
            "complete": True,
            "tables": [],
            "query_ids": [],
            "provenance_ids": [],
        },
    }


def publish(connection, workspace, entity, request, *, ordinal=0, digest=None, legacy=False):
    receipt = uuid4()
    connection.execute(
        """INSERT INTO flyquery_metadata_provenance
        (id,tenant_id,workspace_id,entity_kind,entity_id,payload_json,payload_sha256,manifest_json,
         manifest_sha256,created_by,producer_kind,producer_operation_id,producer_ordinal,producer_size,
         request_json,request_sha256)
        SELECT %s,'tenant',%s,'glossary',t.id,p,public.koinon_json_sha256(p),m,public.koinon_json_sha256(m),
               'reader','manual',%s,%s,%s,r,coalesce(%s,public.koinon_json_sha256(r))
        FROM flyquery_glossary_terms t CROSS JOIN LATERAL
        (SELECT public.koinon_metadata_payload('glossary',to_jsonb(t)) p) payload,
        (SELECT %s::jsonb m,%s::jsonb r) descriptor WHERE t.id=%s""",
        (
            receipt,
            workspace,
            request["operation"],
            ordinal,
            len(request["members"]),
            digest,
            Jsonb(request["manifest"]),
            None if legacy else Jsonb(request),
            entity,
        ),
    )
    connection.execute(
        "UPDATE flyquery_glossary_terms SET source_provenance_id=%s WHERE id=%s", (receipt, entity)
    )
    return receipt


def test_normalized_request_is_immutable_and_previous_receipt_survives(database):
    connection, workspace, _, origin = database
    assert connection.execute(
        "SELECT request_json FROM flyquery_metadata_provenance WHERE id=%s", (origin,)
    ).fetchone() == (None,)
    entity, _ = ledger.glossary(connection, workspace=workspace)
    request = descriptor(workspace, changes={"term": "Example"})
    for invalid in (
        {**request, "other": 1},
        {**request, "actor": "someone"},
        {**request, "members": []},
        {**request, "members": [{**request["members"][0], "target": str(entity)}]},
    ):
        with pytest.raises(psycopg.IntegrityError), connection.transaction():
            publish(connection, workspace, entity, invalid)
    with pytest.raises(psycopg.IntegrityError), connection.transaction():
        publish(connection, workspace, entity, request, digest="0" * 64)
    with connection.transaction():
        receipt = publish(connection, workspace, entity, request)
    assert connection.execute(
        "SELECT request_json,request_sha256=public.koinon_json_sha256(request_json) "
        "FROM flyquery_metadata_provenance WHERE id=%s",
        (receipt,),
    ).fetchone() == (request, True)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        connection.execute(
            "UPDATE flyquery_metadata_provenance SET request_json='{}' WHERE id=%s", (receipt,)
        )
    with pytest.raises(psycopg.errors.CheckViolation):
        connection.execute("DELETE FROM flyquery_glossary_terms WHERE id=%s", (entity,))
    oversized = descriptor(workspace, changes={"text": "a" * (2 * 1024 * 1024)})
    with pytest.raises(psycopg.errors.CheckViolation), connection.transaction():
        publish(connection, workspace, entity, oversized)
    group = descriptor(workspace)
    group["members"] *= 2
    other, _ = ledger.glossary(connection, workspace=workspace)
    digest = connection.execute("SELECT public.koinon_json_sha256(%s)", (Jsonb(group),)).fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation, match="Mixed authoring"), connection.transaction():
        publish(connection, workspace, entity, group)
        publish(connection, workspace, other, group, ordinal=1, digest=digest, legacy=True)
    with pytest.raises(psycopg.IntegrityError), connection.transaction():
        publish(connection, workspace, entity, group)
    assert connection.execute(
        "SELECT count(*) FROM flyquery_metadata_provenance WHERE producer_operation_id=%s",
        (group["operation"],),
    ).fetchone() == (0,)


def remove(connection, request):
    return connection.execute("SELECT public.koinon_delete_metadata(%s)", (Jsonb(request),)).fetchone()[0]


def test_scoped_delete_rolls_back_replays_and_keeps_ancestry(database):
    connection, workspace, _, _ = database
    entity, _ = ledger.glossary(connection, workspace=workspace)
    with connection.transaction():
        origin = publish(connection, workspace, entity, descriptor(workspace))
    revision = connection.execute(
        "SELECT updated_at FROM flyquery_glossary_terms WHERE id=%s", (entity,)
    ).fetchone()[0]
    request = descriptor(
        workspace,
        action="delete",
        target=str(entity),
        prior_provenance=str(origin),
        prior_revision=revision.isoformat(),
    )
    request["manifest"]["provenance_ids"] = [str(origin)]
    member = request["members"][0]
    with pytest.raises(psycopg.IntegrityError):
        remove(connection, {**request, "members": [{**member, "prior_revision": "2001-01-01T00:00:00Z"}]})
    with pytest.raises(RuntimeError), connection.transaction():
        assert remove(connection, request) == entity
        raise RuntimeError("rollback")
    assert connection.execute(
        "SELECT source_provenance_id FROM flyquery_glossary_terms WHERE id=%s", (entity,)
    ).fetchone() == (origin,)
    assert remove(connection, request) == remove(connection, request) == entity
    assert (
        connection.execute("SELECT id FROM flyquery_glossary_terms WHERE id=%s", (entity,)).fetchone() is None
    )
    assert connection.execute(
        "SELECT id FROM flyquery_metadata_provenance WHERE id=%s", (origin,)
    ).fetchone() == (origin,)
    with pytest.raises(psycopg.IntegrityError):
        remove(connection, {**request, "members": [{**member, "changes": {"new": True}}]})
    reused = descriptor(workspace)
    reused["operation"] = request["operation"]
    other, _ = ledger.glossary(connection, workspace=workspace)
    with pytest.raises(psycopg.IntegrityError), connection.transaction():
        publish(connection, workspace, other, reused)
    assert connection.execute(
        "SELECT source_provenance_id FROM flyquery_glossary_terms WHERE id=%s", (other,)
    ).fetchone() == (None,)
    assert connection.execute("SELECT request_json FROM flyquery_metadata_delete_receipts").fetchall() == [
        (request,)
    ]
    for verb in ("UPDATE", "DELETE", "TRUNCATE"):
        assert not connection.execute(
            "SELECT has_table_privilege(current_user, 'flyquery_metadata_delete_receipts', %s)", (verb,)
        ).fetchone()[0]
    connection.execute("SELECT set_config('app.workspace_id',%s,false)", (str(uuid4()),))
    assert connection.execute("SELECT request_json FROM flyquery_metadata_delete_receipts").fetchall() == []
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        remove(connection, request)


def test_concurrent_create_and_delete_compete_for_one_identity(database):
    connection, workspace, original, origin = database
    revision = connection.execute(
        "SELECT updated_at FROM flyquery_glossary_terms WHERE id=%s", (original,)
    ).fetchone()[0]
    create = descriptor(workspace)
    delete = descriptor(
        workspace,
        action="delete",
        target=str(original),
        prior_provenance=str(origin),
        prior_revision=revision.isoformat(),
    )
    delete["operation"] = create["operation"]
    delete["manifest"]["provenance_ids"] = [str(origin)]
    entity, _ = ledger.glossary(connection, workspace=workspace)
    competitor_pid = Queue(maxsize=1)

    def competing_delete():
        with psycopg.connect(connection.info.dsn, password=connection.info.password) as competitor:
            competitor.execute(
                "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id',%s,true)",
                (str(workspace),),
            )
            competitor.execute("SET LOCAL lock_timeout='5s'")
            competitor_pid.put(competitor.info.backend_pid)
            with pytest.raises(psycopg.errors.UniqueViolation):
                remove(competitor, delete)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with connection.transaction():
            publish(connection, workspace, entity, create)
            future = pool.submit(competing_delete)
            pid = competitor_pid.get(timeout=5)
            deadline = monotonic() + 4
            while not connection.execute(
                "SELECT pg_backend_pid()=ANY(pg_blocking_pids(%s))", (pid,)
            ).fetchone()[0]:
                assert monotonic() < deadline, "The competing transaction did not block on the operation key"
        future.result(timeout=10)
    assert connection.execute(
        "SELECT id FROM flyquery_glossary_terms WHERE id=%s", (original,)
    ).fetchone() == (original,)
    assert connection.execute("SELECT count(*) FROM flyquery_metadata_delete_receipts").fetchone() == (0,)


def test_replay_uses_scoped_index_on_populated_delete_ledger(database, source_database):
    connection, workspace, _, _ = database
    target, _, _ = source_database
    with connection.transaction():
        connection.execute(
            "INSERT INTO flyquery_glossary_terms(id,tenant_id,workspace_id,term,definition) "
            "SELECT gen_random_uuid(),'tenant',%s,'history-' || n,'Definition' "
            "FROM generate_series(1,2048) n",
            (workspace,),
        )
        connection.execute(
            """INSERT INTO flyquery_metadata_provenance(id,tenant_id,workspace_id,entity_kind,entity_id,
                payload_json,payload_sha256,manifest_json,manifest_sha256,created_by,producer_kind,
                producer_operation_id,producer_ordinal,producer_size,request_sha256)
            SELECT gen_random_uuid(),t.tenant_id,t.workspace_id,'glossary',t.id,p,
                   public.koinon_json_sha256(p),m,public.koinon_json_sha256(m),'reader','manual',
                   gen_random_uuid(),0,1,repeat('a',64)
            FROM flyquery_glossary_terms t CROSS JOIN LATERAL
            (SELECT public.koinon_metadata_payload('glossary',to_jsonb(t)) p) payload,
            (SELECT %s::jsonb m) manifest WHERE term LIKE 'history-%%'""",
            (Jsonb(descriptor(workspace)["manifest"]),),
        )
        connection.execute(
            "UPDATE flyquery_glossary_terms t SET source_provenance_id=p.id "
            "FROM flyquery_metadata_provenance p "
            "WHERE p.entity_id=t.id AND t.term LIKE 'history-%'"
        )
    connection.execute(
        """SELECT public.koinon_delete_metadata(jsonb_build_object(
            'schema','koinon.structured-metadata-request.v1','tenant',t.tenant_id,'workspace',t.workspace_id,
            'actor','reader','producer','manual','operation',gen_random_uuid(),
            'manifest',jsonb_set(p.manifest_json,'{provenance_ids}',jsonb_build_array(p.id)),
            'members',jsonb_build_array(jsonb_build_object('kind','glossary','action','delete',
                'target',t.id,'prior_provenance',p.id,'prior_revision',to_jsonb(t.updated_at),'changes','{}'::jsonb))))
        FROM flyquery_glossary_terms t JOIN flyquery_metadata_provenance p ON p.id=t.source_provenance_id
        WHERE t.term LIKE 'history-%'"""
    )
    with psycopg.connect(target.set(drivername="postgresql").render_as_string(hide_password=False)) as owner:
        owner.execute("ANALYZE public.flyquery_metadata_delete_receipts")
    count, operation = connection.execute(
        "SELECT count(*),min(producer_operation_id::text) FROM flyquery_metadata_delete_receipts"
    ).fetchone()
    assert count == 2048
    plan = connection.execute(
        """EXPLAIN (ANALYZE,FORMAT JSON) SELECT entity_id,prior_provenance_id
        FROM flyquery_metadata_delete_receipts
        WHERE tenant_id='tenant' AND workspace_id=%s AND created_by='reader' AND producer_kind='manual'
        AND producer_operation_id=%s""",
        (workspace, operation),
    ).fetchone()[0][0]["Plan"]
    assert plan["Actual Rows"] == 1
    nodes = [plan]
    for node in nodes:
        nodes.extend(node.get("Plans", []))
    assert all(node["Node Type"] != "Seq Scan" for node in nodes), plan
    assert any(node.get("Index Name") == "flyquery_metadata_delete_receipts_pkey" for node in nodes), plan


def test_command_result_records_exact_native_effect_and_rolls_back(database):
    connection, workspace, _, _ = database
    entity, _ = ledger.glossary(connection, workspace=workspace, term="Qualified")
    request = descriptor(workspace, changes={"term": "Qualified"})
    with connection.transaction():
        receipt = publish(connection, workspace, entity, request)
        saved = connection.execute(
            "SELECT public.koinon_record_metadata_result(%s,0,%s)", (Jsonb(request), receipt)
        ).fetchone()[0]
    assert saved["id"] == str(entity) and saved["term"] == "Qualified"
    unchanged = descriptor(
        workspace,
        action="update",
        target=str(entity),
        prior_provenance=str(receipt),
        prior_revision=saved["updated_at"],
        changes={"definition": saved["definition"]},
    )
    unchanged["manifest"]["provenance_ids"] = [str(receipt)]

    def record(command):
        return connection.execute(
            "SELECT public.koinon_record_metadata_result(%s,0,%s)", (Jsonb(command), receipt)
        ).fetchone()[0]

    with pytest.raises(RuntimeError), connection.transaction():
        assert record(unchanged) == saved
        raise RuntimeError("roll back")
    assert connection.execute(
        "SELECT count(*) FROM flyquery_metadata_command_results WHERE producer_operation_id=%s",
        (unchanged["operation"],),
    ).fetchone() == (0,)
    with connection.transaction():
        assert record(unchanged) == saved
    assert record(unchanged) == saved
    with pytest.raises(psycopg.IntegrityError):
        record({**unchanged, "members": [{**unchanged["members"][0], "changes": {"definition": "other"}}]})
    with pytest.raises(psycopg.IntegrityError):
        record(
            {
                **unchanged,
                "operation": str(uuid4()),
                "members": [{**unchanged["members"][0], "changes": {"definition": "wrong observable field"}}],
            }
        )
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        connection.execute("DELETE FROM flyquery_metadata_command_results")
    assert connection.execute(
        "SELECT is_noop,result_json FROM flyquery_metadata_command_results WHERE producer_operation_id=%s",
        (unchanged["operation"],),
    ).fetchone() == (True, saved)
    connection.execute("SELECT set_config('app.workspace_id',%s,false)", (str(uuid4()),))
    assert connection.execute("SELECT result_json FROM flyquery_metadata_command_results").fetchall() == []
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        record(unchanged)


def test_simultaneous_unchanged_command_converges_on_one_result(database):
    connection, workspace, _, _ = database
    entity, _ = ledger.glossary(connection, workspace=workspace)
    with connection.transaction():
        receipt = publish(connection, workspace, entity, descriptor(workspace))
    revision = connection.execute(
        "SELECT updated_at FROM flyquery_glossary_terms WHERE id=%s", (entity,)
    ).fetchone()[0]
    request = descriptor(
        workspace,
        action="update",
        target=str(entity),
        prior_provenance=str(receipt),
        prior_revision=revision.isoformat(),
        changes={"definition": "Definition"},
    )
    request["manifest"]["provenance_ids"] = [str(receipt)]
    statement = "SELECT public.koinon_record_metadata_result(%s,0,%s)"
    parameters = (Jsonb(request), receipt)
    pid = Queue(maxsize=1)

    def replay():
        with psycopg.connect(connection.info.dsn, password=connection.info.password) as contender:
            contender.execute("SET LOCAL lock_timeout='6s'")
            contender.execute(
                "SELECT set_config('app.tenant_id','tenant',true),set_config('app.workspace_id',%s,true)",
                (str(workspace),),
            )
            pid.put(contender.info.backend_pid)
            return contender.execute(statement, parameters).fetchone()[0]

    with ThreadPoolExecutor(max_workers=1) as pool:
        with connection.transaction():
            first = connection.execute(statement, parameters).fetchone()[0]
            other = pool.submit(replay)
            backend = pid.get(timeout=5)
            deadline = monotonic() + 5
            while monotonic() < deadline:
                if connection.execute("SELECT pg_blocking_pids(%s)", (backend,)).fetchone()[0]:
                    break
            else:
                pytest.fail("Competing command never waited for the first transaction")
        assert other.result(timeout=6) == first
    assert connection.execute(
        "SELECT count(*) FROM flyquery_metadata_command_results WHERE producer_operation_id=%s",
        (request["operation"],),
    ).fetchone() == (1,)


def test_original_result_lookup_uses_scoped_index_with_populated_command_history(database, source_database):
    connection, workspace, entity, origin = database
    revision = connection.execute(
        "SELECT updated_at FROM flyquery_glossary_terms WHERE id=%s", (entity,)
    ).fetchone()[0]
    request = descriptor(
        workspace,
        action="update",
        target=str(entity),
        prior_provenance=str(origin),
        prior_revision=revision.isoformat(),
        changes={"definition": "Definition"},
    )
    request["manifest"]["provenance_ids"] = [str(origin)]
    assert connection.execute(
        """SELECT count(public.koinon_record_metadata_result(
                 jsonb_set(%s::jsonb,'{operation}',to_jsonb(gen_random_uuid())),0,%s))
             FROM generate_series(1,1024)""",
        (Jsonb(request), origin),
    ).fetchone() == (1024,)
    target, _, _ = source_database
    with psycopg.connect(target.set(drivername="postgresql").render_as_string(hide_password=False)) as owner:
        owner.execute("ANALYZE structured_revision.metadata_command_results")
    operation = connection.execute(
        "SELECT producer_operation_id FROM flyquery_metadata_command_results LIMIT 1"
    ).fetchone()[0]
    plan = connection.execute(
        """EXPLAIN (ANALYZE, FORMAT JSON)
           SELECT request_sha256,result_json FROM public.flyquery_metadata_command_results
           WHERE tenant_id='tenant' AND workspace_id=%s AND created_by='reader'
             AND producer_kind='manual' AND producer_operation_id=%s AND producer_ordinal=0""",
        (workspace, operation),
    ).fetchone()[0][0]["Plan"]
    nodes = [plan]
    for node in nodes:
        nodes.extend(node.get("Plans", []))
    assert plan["Actual Rows"] == 1
    assert all(node["Node Type"] != "Seq Scan" for node in nodes), plan
    assert any(node.get("Index Name") == "metadata_command_results_pkey" for node in nodes), plan


def test_unchanged_command_requires_original_result_fields_to_remain_bound(database):
    connection, workspace, _, _ = database
    entity, _ = ledger.glossary(connection, workspace=workspace)
    with connection.transaction():
        receipt = publish(connection, workspace, entity, descriptor(workspace))
    altered_revision = connection.execute(
        """UPDATE flyquery_glossary_terms SET updated_at=updated_at+interval '1 minute'
           WHERE id=%s RETURNING updated_at""",
        (entity,),
    ).fetchone()[0]
    request = descriptor(
        workspace,
        action="update",
        target=str(entity),
        prior_provenance=str(receipt),
        prior_revision=altered_revision.isoformat(),
        changes={"definition": "Definition"},
    )
    request["manifest"]["provenance_ids"] = [str(receipt)]
    with pytest.raises(psycopg.errors.CheckViolation, match="result"):
        connection.execute("SELECT public.koinon_record_metadata_result(%s,0,%s)", (Jsonb(request), receipt))


def test_group_reuses_immutable_requests_and_supports_out_of_order_binding(database, source_database):
    connection, workspace, _, _ = database
    entities = [ledger.glossary(connection, workspace=workspace, term=term)[0] for term in ("One", "Two")]
    group = descriptor(workspace, changes={"term": "One"})
    group["members"].append({**group["members"][0], "changes": {"term": "Two"}})
    receipts = {}
    with connection.transaction():
        for ordinal in (1, 0):
            receipts[ordinal] = publish(connection, workspace, entities[ordinal], group, ordinal=ordinal)
            result = connection.execute(
                "SELECT public.koinon_record_metadata_result(%s,%s,%s)",
                (Jsonb(group), ordinal, receipts[ordinal]),
            ).fetchone()[0]
            assert result["id"] == str(entities[ordinal])

    assert connection.execute(
        """SELECT producer_ordinal,request_json FROM public.flyquery_metadata_command_results
           WHERE producer_operation_id=%s ORDER BY producer_ordinal""",
        (group["operation"],),
    ).fetchall() == [(0, group), (1, group)]
    target, _, _ = source_database
    with psycopg.connect(target.set(drivername="postgresql").render_as_string(hide_password=False)) as owner:
        assert owner.execute(
            """SELECT count(*),count(noop_request) FROM structured_revision.metadata_command_results
                WHERE producer_operation_id=%s""",
            (group["operation"],),
        ).fetchone() == (2, 0)
    changed = {**group, "members": list(reversed(group["members"]))}
    with pytest.raises(psycopg.errors.UniqueViolation):
        connection.execute(
            "SELECT public.koinon_record_metadata_result(%s,1,%s)", (Jsonb(changed), receipts[1])
        )


def test_upgrade_preserves_normalized_commands_without_fabricating_original_results(source_database):
    target, _, engine = source_database
    uri = target.set(drivername="postgresql").render_as_string(hide_password=False)
    migrate(engine, "0032_metadata_authoring_commands")
    with psycopg.connect(uri) as owner:
        entity, workspace = ledger.glossary(owner, term="Existing")
        request = descriptor(workspace, changes={"term": "Existing"})
        origin = publish(owner, workspace, entity, request)
    migrate(engine, "head")
    with psycopg.connect(uri, autocommit=True) as owner:
        owner.execute(
            "SELECT set_config('app.tenant_id','tenant',false),set_config('app.workspace_id',%s,false)",
            (str(workspace),),
        )
        assert owner.execute(
            """SELECT p.request_json,r.result_json FROM flyquery_metadata_provenance p
               LEFT JOIN flyquery_metadata_command_results r ON r.provenance_id=p.id WHERE p.id=%s""",
            (origin,),
        ).fetchone() == (request, None)
        with pytest.raises(psycopg.errors.CheckViolation):
            owner.execute("SELECT public.koinon_record_metadata_result(%s,0,%s)", (Jsonb(request), origin))
