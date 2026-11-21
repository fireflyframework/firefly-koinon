# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A prepared query cannot replace or fabricate its publication input pins."""

from types import SimpleNamespace
from uuid import UUID

import pytest
from pyfly.kernel import ServiceUnavailableException

from flyquery.core.services.query.prepared import PreparedQuery

TABLE = "00000000-0000-0000-0000-000000000001"
SNAPSHOT = "00000000-0000-0000-0000-000000000002"


def ready_query():
    prepared = PreparedQuery()
    prepared.stage("query", {"query_id": prepared.query_id})
    prepared.seal(SimpleNamespace(query_id=prepared.query_id))
    return prepared


@pytest.mark.asyncio
async def test_publication_manifest_cannot_replace_an_already_bound_snapshot():
    prepared = ready_query()
    prepared.bind_manifest({TABLE: SNAPSHOT})
    with pytest.raises(ServiceUnavailableException):
        prepared.bind_manifest({TABLE: str(UUID(int=3))})


@pytest.mark.asyncio
@pytest.mark.parametrize("pins", [{TABLE: "not-a-snapshot"}, {"not-a-table": SNAPSHOT}, {TABLE: None}])
async def test_publication_manifest_rejects_non_snapshot_identities(pins):
    prepared = ready_query()
    with pytest.raises(ServiceUnavailableException):
        prepared.bind_manifest(pins)


@pytest.mark.asyncio
async def test_publication_manifest_rejects_more_than_five_hundred_inputs():
    prepared = ready_query()
    pins = {str(UUID(int=i)): str(UUID(int=i + 1000)) for i in range(1, 502)}
    with pytest.raises(ServiceUnavailableException):
        prepared.bind_manifest(pins)
