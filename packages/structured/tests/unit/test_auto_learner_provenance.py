# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Automatic examples cannot turn unproved model inputs into trusted metadata."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from pyfly.kernel import ServiceUnavailableException

from flyquery.core.services.examples.auto_learner import AutoLearner
from flyquery.core.services.examples.examples_service import ExamplesService
from flyquery.core.services.query import provenance
from flyquery.core.services.query.prepared import DeferredExamples, PreparedQuery


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["glossary", "metric", "relation", "example"])
async def test_automatic_example_rejects_unproved_model_inputs_before_embedding(kind):
    workspace, dataset = uuid4(), uuid4()
    embedded = []

    async def embed(value):
        embedded.append(value)
        return [1.0]

    async def admit(_kind, rows, _scope):
        return rows

    observer = SimpleNamespace(
        structured_source_operation=object(),
        structured_admission=admit,
        scope=lambda *_args: None,
    )
    prepared = PreparedQuery()
    learner = AutoLearner(ExamplesService(DeferredExamples(prepared), SimpleNamespace(embed=embed)))
    with provenance.observe(
        observer, tenant_id="tenant", workspace_id=workspace, dataset_id=dataset, actor="author"
    ):
        await provenance.admit_rows(kind, [{"id": uuid4()}])
        with pytest.raises(ServiceUnavailableException):
            await learner.maybe_propose(
                tenant_id="tenant",
                workspace_id=workspace,
                dataset_id=dataset,
                question="summarize",
                generated_sql="SELECT 1",
                retries=0,
                pii_findings=[],
                query_id=prepared.query_id,
                row_count=1,
                authorized=True,
            )
    assert embedded == []


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["tenant_id", "workspace_id", "dataset_id"])
async def test_automatic_example_rejects_scope_substitution_before_embedding(changed):
    workspace, dataset = uuid4(), uuid4()
    embedded = []

    async def embed(value):
        embedded.append(value)
        return [1.0]

    observer = SimpleNamespace(structured_source_operation=object(), scope=lambda *_args: None)
    prepared = PreparedQuery()
    learner = AutoLearner(ExamplesService(DeferredExamples(prepared), SimpleNamespace(embed=embed)))
    arguments = dict(tenant_id="tenant", workspace_id=workspace, dataset_id=dataset)
    arguments[changed] = "another-tenant" if changed == "tenant_id" else uuid4()
    with (
        provenance.observe(
            observer, tenant_id="tenant", workspace_id=workspace, dataset_id=dataset, actor="author"
        ),
        pytest.raises(ServiceUnavailableException),
    ):
        await learner.maybe_propose(
            **arguments,
            question="summarize",
            generated_sql="SELECT 1",
            retries=0,
            pii_findings=[],
            query_id=prepared.query_id,
            row_count=1,
            authorized=True,
        )
    assert embedded == []
