# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from unittest.mock import AsyncMock

import pytest
from pyfly.kernel import DataIntegrityException
from test_availability_batch import observer
from test_availability_batch import (
    test_after_native_read_rechecks_current_authority as assert_current_authority,
)
from test_availability_batch import (
    test_availability_and_processing_batch_primary_reads as assert_query_budget,
)
from test_facade import upload
from test_search_batch_postgres import postgres_context as postgres_context

from koinon.knowledge.availability.dtos import AvailabilityRequest

pytestmark = pytest.mark.integration


def upload_adapter(context):
    domains = context[2]
    domains.ensure_workspace = AsyncMock(return_value="native-workspace")
    domains.ingest_document = AsyncMock(return_value={"source_id": "native-source", "n_chunks": 2})


async def test_postgres_availability_and_processing_batch_queries(postgres_context, record_property):
    upload_adapter(postgres_context)
    counts = await assert_query_budget(postgres_context, record_property)
    assert counts["observe"] == [14, 14]


@pytest.mark.parametrize("change", ["membership", "ancestor"])
async def test_postgres_after_native_read_rechecks_authority(postgres_context, change):
    upload_adapter(postgres_context)
    await assert_current_authority(postgres_context, change)


async def test_postgres_rejects_foreign_parent_during_availability_read(postgres_context):
    upload_adapter(postgres_context)
    _, catalog, _, tree, _ = postgres_context
    identifier = (await upload(postgres_context))["assets"][0]["id"]
    service, native = observer(postgres_context)
    collection_id = tree["collection"].id
    repository = catalog.catalog_repository
    collection = await repository.find_by_id(collection_id)
    original_parent = collection.parent_id
    foreign = await catalog.create("issuer|outsider", "south", kind="workspace", name="Foreign")

    async def reparent_during_read(*args):
        collection.parent_id = foreign.id
        await repository.save(collection)
        return {}

    native.observe.side_effect = reparent_during_read
    with pytest.raises(DataIntegrityException) as rejected:
        await service.observe("issuer|reader", "north", AvailabilityRequest(asset_ids=[identifier]))

    assert "cross-tenant catalog history endpoint" in str(rejected.value.__cause__)
    native.observe.assert_awaited_once()
    assert (await repository.find_by_id(collection_id)).parent_id == original_parent
