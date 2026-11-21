# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A trusted memory publisher atomically binds original references to their selected pins."""

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from koinon.answers.release_backfill import MaintenanceUnit
from koinon.answers.release_proof_dtos import ReleaseProjectionClaim
from tests.answers.test_release_proof_postgres import (
    _proof_database,
    claim_coverage,
    insert_release,
    seed,
    seed_memory,
    seed_source_catalog,
)


@pytest.fixture
def originals():
    yield from _proof_database("heads")


async def test_verified_memory_publication_seals_each_exact_source_ordinal(originals):
    from koinon.assistants.memory.mappers import digest

    db = originals
    case = seed(db)
    seed_source_catalog(db, case)
    seed_memory(db, case)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
        assert owner.execute("SELECT to_regclass('koinon_recorded.memory_source_originals')").fetchone()[0], (
            "Remembered source occurrences need immutable private storage"
        )
    claim = ReleaseProjectionClaim.model_validate(claim_coverage(db, case))
    engine = create_async_engine(
        db.url.set(drivername="postgresql+asyncpg", username=db.roles["maintenance"])
    )
    try:
        async with AsyncSession(engine) as session, session.begin():
            unit = MaintenanceUnit(session)
            (cursor,) = await unit.candidates(claim, limit=1)
            await unit.process(claim, cursor)
    finally:
        await engine.dispose()
    with psycopg.connect(str(db.url)) as owner:
        entries = owner.execute(
            """
            SELECT source_ordinal,parent_result_id,parent_canonical,
                   reference_canonical,reference_native,identity
            FROM koinon_recorded.memory_source_originals WHERE release_id=%s ORDER BY source_ordinal
        """,
            (case.ids["release"],),
        ).fetchall()
        assert len(entries) == 2
        for ordinal, (position, parent, parent_hash, reference_hash, native_hash, identity) in enumerate(
            entries
        ):
            raw = case.payload["source_manifest"]["sources"][ordinal]
            assert (position, parent, parent_hash, reference_hash) == (
                ordinal,
                case.ids["pin"],
                digest({"kind": "search", "payload": case.payload}),
                digest(raw),
            )
            assert len(native_hash) == 64 and identity["id"] == raw["id"]
            assert "title" not in identity and "quote" not in identity and "section" not in identity
        for role in db.roles.values():
            assert not owner.execute(
                "SELECT has_table_privilege(%s,'koinon_recorded.memory_source_originals','INSERT')", (role,)
            ).fetchone()[0]


async def test_historical_part_comparison_binds_release_generation_and_every_original_ordinal(originals):
    from psycopg.types.json import Jsonb

    from koinon.answers.release_proof_dtos import MemoryIntegrityCapture
    from koinon.assistants.entities import ToolResult

    db = originals
    case = seed(db)
    remembered = seed(db, conversation=case)
    seed_source_catalog(db, case)
    raw = case.payload["source_manifest"]["sources"][0]
    selected = {k: v for k, v in raw.items() if k != "title"}
    payload = {**remembered.payload, "source_manifest": {"complete": True, "sources": [raw, raw]}}
    with db.engine.begin() as sql:
        sql.execute(
            ToolResult.__table__.update()
            .where(ToolResult.id == remembered.ids["pin"])
            .values(payload=payload)
        )
    seed_memory(db, case, remembers=remembered)
    with psycopg.connect(str(db.url)) as owner:
        insert_release(owner, case)
    claim = ReleaseProjectionClaim.model_validate(claim_coverage(db, case))
    engine = create_async_engine(
        db.url.set(drivername="postgresql+asyncpg", username=db.roles["maintenance"])
    )
    try:
        async with AsyncSession(engine) as session, session.begin():
            unit = MaintenanceUnit(session)
            (cursor,) = await unit.candidates(claim, limit=1)
            await unit.process(claim, cursor)
    finally:
        await engine.dispose()
    with psycopg.connect(str(db.url)) as owner:
        memory = MemoryIntegrityCapture.model_validate(
            owner.execute(
                "SELECT public.koinon_stored_release_memory(%s)", (case.ids["release"],)
            ).fetchone()[0]
        )
    dep = memory.dependencies[0]
    pin = dep.result_pins[0]
    wanted = dict(
        release=case.ids["release"],
        generation=case.ids["generation"],
        state=memory.native_state_sha256,
        dependency=dep.ordinal,
        dep_generation=dep.generation_id,
        dep_native=dep.native_sha256,
        pin=0,
        id=pin.id,
        run=pin.run_id,
        kind=pin.kind,
        canonical=pin.sha256,
        native=pin.native_sha256,
    )
    signature = "public.koinon_compare_recorded_part_originals(text,text,jsonb,jsonb)"
    with psycopg.connect(str(db.url.set(username=db.roles["api"]))) as api:
        assert api.execute("SELECT to_regprocedure(%s)", (signature,)).fetchone()[0], (
            "historical read requires an exact original comparator"
        )

        def compare(candidates, source=selected):
            return api.execute(
                "SELECT public.koinon_compare_recorded_part_originals(%s,%s,%s,%s)",
                ("issuer|owner", case.ids["tenant"], Jsonb(candidates), Jsonb(source)),
            ).fetchone()[0]

        match = compare([wanted])
        assert [item["ordinal"] for item in match] == [0, 1]
        assert all(item["pin"] == pin.id and len(item["canonical"]) == 64 for item in match)
        assert all(item["target"] is None for item in match)
        assert "Protected title" not in repr(match)
        from types import SimpleNamespace

        from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
        from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from koinon.answers.release_proof_dtos import ReleaseProofSource
        from koinon.assistants.memory.egress_repository import MemoryEgressRepository
        from koinon.assistants.memory.recorded_current import RecordedOwnerCurrentPolicy
        from koinon.catalog.errors import AccessDenied
        from koinon.evidence.recorded_documents import recorded_invocation
        from koinon.evidence.recorded_dtos import RecordedDocumentReadInput

        header = SimpleNamespace(release_result_id=case.ids["release"], generation_id=case.ids["generation"])
        proof = SimpleNamespace(header=header, memory_branch="historical", memory=memory)
        wanted_source = ReleaseProofSource(
            **{k: v for k, v in selected.items() if k != "id"},
            source_reference_id=raw["id"],
            supporting_result_ids=(case.ids["pin"],),
        )
        runtime = create_async_engine(db.url.set(drivername="postgresql+asyncpg", username=db.roles["api"]))
        registry = TransactionManagerRegistry()
        registry.register(
            SqlAlchemyTransactionManager(sessionmaker=async_sessionmaker(runtime), name="primary")
        )
        repository = MemoryEgressRepository()
        body = RecordedDocumentReadInput(
            source_reference_id=raw["id"],
            context={"kind": "run", "run_id": case.ids["run"], "message_id": case.ids["message"]},
        )
        request = SimpleNamespace(
            owner="issuer|owner",
            tenant_id=case.ids["tenant"],
            proofs=(proof,),
            requested_source=wanted_source,
            reader_subject="issuer|owner",
        )
        try:
            with (
                bind_registry(registry),
                recorded_invocation(request.owner, request.tenant_id, body) as invocation,
            ):
                invocation.memory_request = request
                safe, matched = await repository.recorded_replay_results(
                    request.owner, request.tenant_id, (pin,), historical=((proof,), wanted_source)
                )
                assert [x["ordinal"] for x in matched] == [0, 1]
                assert set(safe[pin.id].payload) == {"asset_ids"}
                with pytest.raises(AccessDenied):
                    await RecordedOwnerCurrentPolicy(None, repository)._remembered(request, None, None, {})
        finally:
            await runtime.dispose()
        for change in (
            {"release": "missing"},
            {"generation": "wrong"},
            {"dep_generation": "other"},
            {"dep_native": "d" * 64},
            {"native": "d" * 64},
            {"canonical": "d" * 64},
            {"pin": 1},
        ):
            assert compare([{**wanted, **change}]) is None
        assert compare([wanted, wanted]) is None
        assert compare([wanted], {**selected, "asset_id": "wrong"}) is None
        with db.engine.begin() as sql:
            sql.execute(
                ToolResult.__table__.update()
                .where(ToolResult.id == pin.id)
                .values(
                    payload={
                        **payload,
                        "source_manifest": {"complete": True, "sources": [raw, {**raw, "title": "changed"}]},
                    }
                )
            )
        assert compare([wanted]) is None
