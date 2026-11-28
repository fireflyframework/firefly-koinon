# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Durable API families isolate receipts without reclassifying mapping history."""

from datetime import UTC, datetime
from uuid import uuid4

import psycopg
import pytest
import sqlalchemy as sa
from alembic import command
from psycopg import sql
from psycopg.types.json import Json
from test_source_concurrency_postgres import source_sessions as source_sessions
from test_source_migration_postgres import ROOT, load, upgrade_sources
from test_source_migration_postgres import source_database as source_database
from test_source_validation_schema_postgres import advance, begin
from test_sync_schema_postgres import seed_operational_mapping

pytestmark = pytest.mark.integration

TABLES = (
    "koinon_content_mapping_validations",
    "koinon_content_policies",
    "koinon_content_policy_operations",
    "koinon_content_control_operations",
)


def test_api_family_is_persisted_with_legacy_default(source_database):
    _, _, engine = source_database
    upgrade_sources(engine)
    inspector = sa.inspect(engine)
    for table in TABLES:
        columns = {column["name"]: column for column in inspector.get_columns(table)}
        assert "api_version" in columns, table
        family = columns["api_version"]
        assert isinstance(family["type"], sa.SmallInteger)
        assert family["nullable"] is False
        assert family["default"] == "1"


def policy(connection, family=2, *, marker=2, identifier="api-policy", revision=1):
    envelope = {} if marker is None else {"api_version": marker}
    connection.execute(
        "INSERT INTO koinon_content_policies(id,tenant_id,owner,mapping_id,revision,"
        "mapping_revision,authority_sha256,policy_json,policy_sha256,root_ancestry_json,"
        "review_id,review_digest,review_expires_at,created_at,api_version) "
        "VALUES(%s,'retained','issuer|alice','mapping',%s,1,%s,%s,%s,'[\"root\"]',"
        "%s,%s,now()+interval '1 day',now(),%s)",
        (identifier, revision, "a" * 64, Json(envelope), "b" * 64, str(uuid4()), "c" * 64, family),
    )


def policy_receipt(connection, family=2, *, wire_family=2, operation=None, policy_id="api-policy"):
    operation = operation or str(uuid4())
    identifier = str(uuid4())
    revision, digest, expires = connection.execute(
        "SELECT revision,review_digest,review_expires_at FROM koinon_content_policies WHERE id=%s",
        (policy_id,),
    ).fetchone()
    result = dict(
        schema=f"koinon.source-policy-operation.v{wire_family}",
        receipt_id=identifier,
        operation_id=operation,
        action="review",
        mapping_id="mapping",
        policy_id=policy_id,
        expected_policy_revision=None if revision == 1 else revision - 1,
        result_policy_revision=revision,
        review_digest=digest,
        review_expires_at=expires.isoformat(),
        disposition="reviewed",
    )
    connection.execute(
        "INSERT INTO koinon_content_policy_operations(id,tenant_id,owner,operation_id,action,"
        "mapping_id,policy_id,expected_policy_revision,result_policy_revision,payload_sha256,"
        "result_json,created_at,api_version) VALUES(%s,'retained','issuer|alice',%s,'review',"
        "'mapping',%s,%s,%s,%s,%s,now(),%s)",
        (
            identifier,
            operation,
            policy_id,
            result["expected_policy_revision"],
            revision,
            "d" * 64,
            Json(result),
            family,
        ),
    )
    return identifier, result


async def test_validation_family_cannot_change_during_cleanup(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        identifier = begin(connection, api_version=2)
        with pytest.raises(psycopg.errors.CheckViolation, match="API family"), connection.transaction():
            advance(connection, identifier, api_version=1)
        advance(
            connection,
            identifier,
            state="cleaning",
            cleanup_reason="abandoned",
            request_ciphertext=None,
            root_proof_ciphertext=None,
            walk_ciphertext=None,
            checkpoint_ciphertext=None,
        )
        assert connection.execute(
            "SELECT api_version,request_ciphertext FROM koinon_content_mapping_validations WHERE id=%s",
            (identifier,),
        ).fetchone() == (2, None)


@pytest.mark.parametrize("family,marker", [(1, 2), (2, None), (2, 1), (2, "2")])
async def test_policy_family_matches_immutable_envelope(source_sessions, family, marker):
    _, uri = source_sessions
    with (
        psycopg.connect(uri) as connection,
        pytest.raises(psycopg.errors.CheckViolation, match="API family"),
        connection.transaction(),
    ):
        policy(connection, family, marker=marker)


async def test_runtime_can_record_v2_policy_receipt_for_schema1_mapping(source_sessions, source_database):
    _, uri = source_sessions
    _, role, _ = source_database
    with psycopg.connect(uri) as connection:
        for table in TABLES:
            load("deploy/provision_roles.py").grant_table(connection, table, role)
        connection.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
        policy(connection)
        identifier, result = policy_receipt(connection)
        assert connection.execute(
            "SELECT api_version,result_json FROM koinon_content_policy_operations WHERE id=%s",
            (identifier,),
        ).fetchone() == (2, result)
        assert connection.execute(
            "SELECT schema_version FROM koinon_content_mappings WHERE id='mapping'"
        ).fetchone() == (1,)


async def test_policy_receipt_rejects_cross_family_and_wrong_wire_schema(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        policy(connection)
        for family, wire_family in ((1, 1), (2, 1)):
            with pytest.raises(psycopg.errors.CheckViolation), connection.transaction():
                policy_receipt(connection, family, wire_family=wire_family)


async def test_operation_identity_remains_unique_across_api_families(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        policy(connection, 1, marker=None, identifier="v1")
        policy(connection, 2, marker=2, identifier="v2", revision=2)
        operation = str(uuid4())
        policy_receipt(connection, 1, wire_family=1, operation=operation, policy_id="v1")
        with pytest.raises(psycopg.errors.UniqueViolation), connection.transaction():
            policy_receipt(connection, 2, wire_family=2, operation=operation, policy_id="v2")
        assert connection.execute(
            "SELECT count(*) FROM koinon_content_policy_operations WHERE operation_id=%s", (operation,)
        ).fetchone() == (1,)


def test_forward_upgrade_preserves_original_receipts_and_validation(source_database):
    target, _, engine = source_database
    with engine.connect() as connection:
        config = load("deploy/migrate.py").history_config(
            "native", ROOT / "deploy/migrations/native_versions", connection
        )
        command.upgrade(config, "koinon_0064_folder_processing")
        connection.commit()
    with psycopg.connect(target.render_as_string(hide_password=False)) as connection:
        seed_operational_mapping(connection)
        begin(connection)
        from test_source_controls_postgres import receipt

        receipt(connection)
        before = {
            table: connection.execute(
                sql.SQL("SELECT to_jsonb(r) FROM {} r").format(sql.Identifier(table))
            ).fetchall()
            for table in TABLES
        }
    upgrade_sources(engine)
    with psycopg.connect(target.render_as_string(hide_password=False)) as connection:
        for table, original in before.items():
            after = connection.execute(
                sql.SQL("SELECT to_jsonb(r)-'api_version' FROM {} r").format(sql.Identifier(table))
            ).fetchall()
            assert after == original
            assert connection.execute(
                sql.SQL("SELECT DISTINCT api_version FROM {}").format(sql.Identifier(table))
            ).fetchall() == [(1,)]


def test_fresh_metadata_enforces_same_api_family_contract(source_database):
    from pyfly.data.relational.sqlalchemy import Base

    from koinon.integrations.content_sources.mapping_validation_entities import SourceMappingValidation
    from koinon.integrations.content_sources.sync_entities import (
        SourceControlOperation,
        SourceMappingPolicy,
        SourcePolicyOperation,
        SourceSyncState,
    )

    target, _, _ = source_database
    name = "source_api_metadata_" + uuid4().hex[:12]
    url = target.set(database=name)
    engine = sa.create_engine(url.set(drivername="postgresql+psycopg"))
    with psycopg.connect(target.render_as_string(hide_password=False), autocommit=True) as owner:
        owner.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(sql.Identifier(name))
        )
    try:
        selected = {
            e.__table__
            for e in (
                SourceMappingValidation,
                SourceMappingPolicy,
                SourcePolicyOperation,
                SourceControlOperation,
                SourceSyncState,
            )
        }
        pending = list(selected)
        while pending:
            for key in pending.pop().foreign_keys:
                if key.column.table not in selected:
                    selected.add(key.column.table)
                    pending.append(key.column.table)
        Base.metadata.create_all(engine, tables=list(selected))
        with psycopg.connect(url.render_as_string(hide_password=False)) as connection:
            connection.execute(
                "INSERT INTO lattice_tenants(id,name,created_at) VALUES('retained','Retained',now())"
            )
            seed_operational_mapping(connection)
            policy(connection, identifier="v2", revision=2)
            identifier, result = policy_receipt(connection, policy_id="v2")
            assert connection.execute(
                "SELECT api_version,result_json FROM koinon_content_policy_operations WHERE id=%s",
                (identifier,),
            ).fetchone() == (2, result)
            with pytest.raises(psycopg.errors.CheckViolation, match="API family"), connection.transaction():
                connection.execute("UPDATE koinon_content_policies SET api_version=1 WHERE id='v2'")
    finally:
        engine.dispose()
        with psycopg.connect(target.render_as_string(hide_password=False), autocommit=True) as owner:
            owner.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


async def test_family_page_uses_index_with_retained_history(source_sessions, record_property):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        for number in range(501):
            identifier = begin(connection, api_version=2 if number == 500 else 1)
            advance(
                connection,
                identifier,
                state="cleaning",
                cleanup_reason="abandoned",
                request_ciphertext=None,
                root_proof_ciphertext=None,
                walk_ciphertext=None,
                checkpoint_ciphertext=None,
            )
            advance(connection, identifier, state="abandoned", payload_released_at=datetime.now(UTC))
        connection.execute("ANALYZE koinon_content_mapping_validations")
        query = (
            "SELECT id,revision,state,session_hash,created_at,expires_at "
            "FROM koinon_content_mapping_validations WHERE tenant_id='retained' "
            "AND owner='issuer|alice' AND api_version=2 ORDER BY created_at DESC,id DESC LIMIT 26"
        )
        plan = connection.execute("EXPLAIN(ANALYZE,BUFFERS,FORMAT JSON) " + query).fetchone()[0][0]
        record_property("api_family_page_plan", plan)
        assert connection.execute(query).fetchone()[0] == identifier
        assert "ix_content_validation_family" in str(plan)
        assert "Seq Scan" not in str(plan)
        assert plan["Plan"]["Actual Rows"] == 1


@pytest.mark.parametrize("family", [0, 3, None])
async def test_validation_rejects_unknown_or_missing_api_family(source_sessions, family):
    _, uri = source_sessions
    with (
        psycopg.connect(uri) as connection,
        pytest.raises((psycopg.errors.CheckViolation, psycopg.errors.NotNullViolation)),
        connection.transaction(),
    ):
        begin(connection, api_version=family)


async def test_validation_assertion_detects_removed_family_guard(source_sessions):
    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        identifier = begin(connection, api_version=2)
        with connection.transaction(force_rollback=True):
            connection.execute(
                "DROP TRIGGER aa_guard_source_api_family ON koinon_content_mapping_validations"
            )
            with (
                pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"),
                pytest.raises(psycopg.errors.CheckViolation),
                connection.transaction(),
            ):
                advance(connection, identifier, api_version=1)
        with pytest.raises(psycopg.errors.CheckViolation, match="API family"), connection.transaction():
            advance(connection, identifier, api_version=1)


async def test_receipt_assertion_detects_removed_family_match(source_sessions):
    from koinon.integrations.content_sources.api_family_guards import POLICY_RECEIPT_GUARD

    _, uri = source_sessions
    with psycopg.connect(uri) as connection:
        policy(connection)
        mutant = POLICY_RECEIPT_GUARD.replace("OR p.api_version IS DISTINCT FROM NEW.api_version", "")
        assert mutant != POLICY_RECEIPT_GUARD
        with connection.transaction(force_rollback=True):
            connection.execute(mutant)
            with (
                pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"),
                pytest.raises(psycopg.errors.CheckViolation),
                connection.transaction(),
            ):
                policy_receipt(connection, 1, wire_family=1)
        with pytest.raises(psycopg.errors.CheckViolation), connection.transaction():
            policy_receipt(connection, 1, wire_family=1)
