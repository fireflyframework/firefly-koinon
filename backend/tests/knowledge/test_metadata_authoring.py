# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Actual automatic-example publication against the owned native PostgreSQL fixture."""

import importlib.util
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from flyquery.core.services.examples.auto_learner import AutoLearner
from flyquery.core.services.examples.examples_repository import ExamplesRepository
from flyquery.core.services.examples.examples_service import ExamplesService
from flyquery.core.services.query import provenance
from flyquery.core.services.query.consumer_context import bind_consumer_context
from flyquery.core.services.query.prepared import DeferredQueries, PreparedQuery
from flyquery.core.services.query.query_repository import QueryRepository
from flyquery.data import StructuredSessionBinding
from pyfly.data.transaction import infrastructure_unit
from pyfly.kernel import ServiceUnavailableException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

pytestmark = pytest.mark.integration

_spec = importlib.util.spec_from_file_location(
    "authoring_structured_fixture", Path(__file__).with_name("test_source_structured_runtime.py")
)
_fixture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture)
source_database = _fixture.source_database
structured_database = _fixture.structured_database


@contextmanager
def authoring_scope(fixture):
    observer = SimpleNamespace(structured_source_operation=object(), scope=lambda *_args: None)
    with (
        bind_consumer_context({"actor": "author"}),
        provenance.observe(
            observer,
            tenant_id="retained",
            workspace_id=fixture.workspace,
            dataset_id=fixture.dataset,
            actor="author",
        ),
    ):
        yield


async def prepare_example(fixture, examples):
    prepared = PreparedQuery()
    await DeferredQueries(prepared).create_query(
        tenant_id="retained",
        workspace_id=fixture.workspace,
        dataset_id=fixture.dataset,
        question="Count",
        semantic_path_taken="SYNTHESIS",
        candidates_json=[],
        chosen_candidate_index=0,
        executed_sql="SELECT 1",
        ast_classification="SELECT",
        execution_status="OK",
        retries=0,
        row_count=1,
        elapsed_ms=1,
        clarification_emitted=False,
        clarification_json=None,
        pii_findings_json=None,
        error_json=None,
    )
    await (
        AutoLearner(ExamplesService(examples))
        .deferred(prepared)
        .maybe_propose(
            tenant_id="retained",
            workspace_id=fixture.workspace,
            dataset_id=fixture.dataset,
            question="Count",
            generated_sql="SELECT 1",
            retries=0,
            pii_findings=[],
            query_id=prepared.query_id,
            row_count=1,
            authorized=True,
        )
    )
    prepared.seal(SimpleNamespace(query_id=prepared.query_id))
    return prepared


async def test_automatic_example_commits_original_full_query_inputs_with_native_hashes(structured_database):
    fixture = structured_database
    binding = StructuredSessionBinding(fixture.source.sessionmaker)
    examples = ExamplesRepository(binding)
    queries = QueryRepository(binding)
    with authoring_scope(fixture):
        prepared = await prepare_example(fixture, examples)
        # The model saw this input even though its final SQL names no table.
        prepared.bind_manifest({str(fixture.table): str(fixture.snapshot)})
        async with infrastructure_unit(fixture.source):
            await prepared.publish(queries, None, examples)

    async with infrastructure_unit(fixture.source, read_only=True) as session:
        rows = (
            (
                await session.execute(
                    text(
                        "SELECT e.source_provenance_id, p.manifest_json, p.created_by, "
                        "p.producer_operation_id, p.payload_json="
                        "public.koinon_metadata_payload('example',to_jsonb(e)) AS payload_matches, "
                        "p.payload_sha256=public.koinon_json_sha256(p.payload_json) AS hash_matches "
                        "FROM flyquery_examples e LEFT JOIN flyquery_metadata_provenance p "
                        "ON p.id=e.source_provenance_id "
                        "WHERE e.workspace_id=:workspace"
                    ),
                    {"workspace": fixture.workspace},
                )
            )
            .mappings()
            .all()
        )
    assert len(rows) == 1
    row = rows[0]
    assert row["source_provenance_id"] is not None
    assert row["manifest_json"] == {
        "schema": "koinon.structured-metadata-provenance.v1",
        "complete": True,
        "tables": [
            {
                "dataset_id": str(fixture.dataset),
                "table_id": str(fixture.table),
                "snapshot_id": str(fixture.snapshot),
            }
        ],
        "provenance_ids": [],
        "query_ids": [str(prepared.query_id)],
    }
    assert row["created_by"] == "author"
    assert row["producer_operation_id"] == prepared.query_id
    assert row["payload_matches"] is True
    assert row["hash_matches"] is True


@pytest.mark.parametrize("manifest", ["missing", "unknown_snapshot"])
async def test_automatic_example_requires_a_verified_manifest_before_committing(
    structured_database, manifest
):
    fixture = structured_database
    binding = StructuredSessionBinding(fixture.source.sessionmaker)
    examples = ExamplesRepository(binding)
    with authoring_scope(fixture):
        prepared = await prepare_example(fixture, examples)
        if manifest == "unknown_snapshot":
            prepared.bind_manifest({str(fixture.table): str(uuid4())})
            failure = pytest.raises(IntegrityError, match="invalid metadata snapshot pin")
        else:
            failure = pytest.raises(ServiceUnavailableException, match="manifest")
        with failure:
            async with infrastructure_unit(fixture.source):
                await prepared.publish(QueryRepository(binding), None, examples)

    async with infrastructure_unit(fixture.source, read_only=True) as session:
        counts = await session.execute(
            text(
                "SELECT (SELECT count(*) FROM flyquery_queries), "
                "(SELECT count(*) FROM flyquery_examples), "
                "(SELECT count(*) FROM flyquery_metadata_provenance)"
            )
        )
        assert counts.one() == (0, 0, 0)
