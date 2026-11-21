# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Requested-only source evidence checks from the selected generation under the runtime role."""

import pytest
from pyfly.data.relational.sqlalchemy.transaction_manager import SqlAlchemyTransactionManager
from pyfly.data.transaction.registry import TransactionManagerRegistry, bind_registry
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from koinon.answers.release_proof_dtos import ReleaseProofSource
from koinon.assistants.entities import ToolResult
from koinon.assistants.memory.egress_repository import MemoryEgressRepository
from koinon.catalog.errors import AccessDenied
from tests.answers.test_release_proof_postgres import _proof_database, seed


@pytest.fixture
def retained():
    yield from _proof_database("heads")


async def test_requested_part_requires_every_source_occurrence_under_api_role(retained):
    db = retained
    case = seed(db)
    ref = case.payload["source_manifest"]["sources"][0]
    requested = ReleaseProofSource(
        **{key: value for key, value in ref.items() if key not in {"id", "title"}},
        source_reference_id=ref["id"],
        supporting_result_ids=(case.ids["pin"],),
    )

    def stored(*sources, complete=True):
        payload = {**case.payload, "source_manifest": {"complete": complete, "sources": sources}}
        with db.engine.begin() as connection:
            connection.execute(
                ToolResult.__table__.update().where(ToolResult.id == case.ids["pin"]).values(payload=payload)
            )

    engine = create_async_engine(db.url.set(drivername="postgresql+asyncpg", username=db.roles["api"]))
    registry = TransactionManagerRegistry()
    registry.register(SqlAlchemyTransactionManager(sessionmaker=async_sessionmaker(engine), name="primary"))
    repository = MemoryEgressRepository()

    async def lookup(**kwargs):
        return await repository.recorded_current_evidence(
            "issuer|owner",
            case.ids["tenant"],
            {case.ids["run"]: case.ids["generation"]},
            requested_part=requested,
            **kwargs,
        )

    try:
        with bind_registry(registry):
            stored(ref)
            (eligible,) = await lookup()
            assert eligible.run_id == case.ids["run"] and "Protected title" not in repr(eligible)
            for values in (
                [ref, ref],
                [{**ref, "asset_id": "other"}],
                [{**ref, "chunk_id": "unrelated"}],
                [{**ref, "quote": ""}],
                [{**ref, "query_id": "unknown"}],
                [{**ref, "title": {"nested": "hidden"}}],
                [{**ref, "private": None}],
                [{**ref, "source_part_sha256": "c" * 64}],
            ):
                stored(*values)
                with pytest.raises(AccessDenied):
                    await lookup()
            stored(ref)
            with db.engine.begin() as connection:
                connection.execute(
                    ToolResult.__table__.insert().values(
                        id="second-support",
                        run_id=case.ids["run"],
                        kind="search",
                        payload={**case.payload, "source_manifest": {"complete": True, "sources": [ref]}},
                    )
                )
            both = (case.ids["pin"], "second-support")
            with pytest.raises(AccessDenied):
                await lookup()
            (eligible,) = await lookup(supporting_result_ids=both)
            assert {r.id for r in eligible.results}.issuperset(both)
            for invalid in (("second-support",), (*both, "absent"), both * 1001):
                with pytest.raises(AccessDenied):
                    await lookup(supporting_result_ids=invalid)
            stored(ref, complete=False)
            with pytest.raises(AccessDenied):
                await lookup()
    finally:
        await engine.dispose()
