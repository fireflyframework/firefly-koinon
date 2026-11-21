# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A first Chroma route cannot overtake an in-flight native-only acknowledgement."""

from dataclasses import asdict, replace
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from .test_projection_journal import journal, native_write, prepare, scope
from .test_projection_journal import route as route
from .test_source_head_revision import HOLD, seed
from .test_source_head_revision import database as database


@pytest.fixture
def unrouted_database():
    # Enrollment is permanent. Keep the first-route fixture independent of the projected workspace.
    yield from database.__wrapped__()


def test_first_route_waits_for_the_native_publication_hold(unrouted_database):
    db, _, _ = unrouted_database
    with psycopg.connect(db) as primary, psycopg.connect(db) as operator:
        receipt = seed(primary, str(uuid4()))
        primary.commit()
        assert primary.execute(HOLD, receipt).fetchone() == (True,)
        insert = "INSERT INTO canon_revision.projection_routes VALUES ('tenant','docs',1,'first',false)"
        with pytest.raises(psycopg.errors.LockNotAvailable), operator.transaction(force_rollback=True):
            operator.execute("SET LOCAL lock_timeout='150ms'")
            operator.execute(insert)
        primary.commit()
        assert operator.execute(insert).rowcount == 1
        operator.rollback()


def projected_hold(connection, target):
    scope(connection)
    return connection.execute(
        "SELECT canon_revision.hold_acknowledged_projection(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            target.tenant_id,
            target.workspace_id,
            target.source_id,
            target.operation_id,
            target.attempt_id,
            target.descriptor_sha256,
            target.version_id,
            target.extraction_id,
            target.source_revision,
            target.processor_revision,
            target.record_count,
        ),
    ).fetchone()[0]


def test_generation_hold_tracks_the_verified_target_and_epoch(route):
    db, _, embedding_set = route
    source = str(uuid4())
    with psycopg.connect(db, autocommit=True) as primary, psycopg.connect(db) as operator:
        with primary.transaction():
            seed(primary, source)
            target, body = prepare(primary, embedding_set, source)
            projection = Jsonb(asdict(target))
            token = journal(primary, "claim", projection, 120)
        with primary.transaction():
            assert not projected_hold(primary, target)
            journal(primary, "begin", projection, token)
            native_write(primary, target, body)
            journal(primary, "activate", projection, token, target.manifest_digest, target.record_count)
        with primary.transaction():
            assert projected_hold(primary, target)
            for changed in (
                {"processor_revision": "another"},
                {"source_revision": "older"},
                {"attempt_id": str(uuid4())},
                {"version_id": str(uuid4())},
                {"descriptor_sha256": "1" * 64},
                {"extraction_id": str(uuid4())},
                {"record_count": target.record_count + 1},
            ):
                assert not projected_hold(primary, replace(target, **changed))
            for change in (
                "UPDATE canon_revision.projection_routes SET enabled=false WHERE workspace_id='docs'",
                "UPDATE canon_revision.projection_targets SET state='retired' WHERE state='ready'",
            ):
                with (
                    pytest.raises(psycopg.errors.LockNotAvailable),
                    operator.transaction(force_rollback=True),
                ):
                    operator.execute("SET LOCAL lock_timeout='150ms'")
                    operator.execute(change)
        with primary.transaction(force_rollback=True):
            primary.execute(
                "UPDATE canon_revision.projection_routes SET enabled=false WHERE workspace_id='docs'"
            )
            assert not projected_hold(primary, target)
            primary.execute(
                "UPDATE canon_revision.projection_routes SET enabled=true,route_revision=2 "
                "WHERE workspace_id='docs'"
            )
            assert not projected_hold(primary, target)
        with primary.transaction(force_rollback=True):
            primary.execute(
                "UPDATE canon_revision.projection_targets SET generation_id=%s WHERE generation_id=%s",
                (uuid4(), target.generation_id),
            )
            assert not projected_hold(primary, target)
