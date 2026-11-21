# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Isolated compatibility policy checks; no routes, providers or protected data."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from starlette.requests import Request
from starlette.responses import Response

from koinon.catalog.errors import AccessDenied
from koinon.integrations.content_sources.errors import SourceError
from koinon.knowledge.legacy_read import LegacyReadAdmission
from koinon.web.legacy_security import LegacyMembershipFilter, LegacyOperationPolicies


def request(query=b""):
    return Request(
        {"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": query, "state": {}}
    )


def admission(facade, enabled=True):
    policies = LegacyOperationPolicies()
    capabilities = SimpleNamespace(domains={key: {"registered": enabled} for key in ("canon", "structured")})
    return LegacyReadAdmission(facade, SimpleNamespace(), policies, capabilities), policies


def source_admission(events, operation, *, reader_available=True):
    class Bindings:
        async def find_all(self, **scope):
            return [SimpleNamespace(native_workspace_id="native-workspace")]

    class Reader:
        async def legacy_document(self, actor, tenant, workspace, native_workspace, identifier):
            events.append(("source-policy", actor, tenant, workspace, native_workspace, identifier))
            return operation

    class Knowledge:
        bindings = Bindings()
        source_reader = SimpleNamespace(get=lambda: Reader() if reader_available else None)

        async def _chain(self, actor, tenant, identifier, *, identities_only):
            assert identities_only
            return [SimpleNamespace(workspace_id="workspace")]

    policies = LegacyOperationPolicies()
    guard = LegacyReadAdmission(
        Knowledge(),
        SimpleNamespace(),
        policies,
        SimpleNamespace(domains={domain: {"registered": True} for domain in ("canon", "structured")}),
    )

    async def identity_only(domain, kind, identifier, tenant, workspace):
        events.append(("native-identity", identifier))
        return {"id": identifier, "tenant_id": tenant, "workspace_id": workspace}

    guard._lookup = identity_only
    return guard, policies


async def test_authorized_read_retains_source_operation_before_native_identity_lookup():
    events, operation = [], object()
    guard, _ = source_admission(events, operation)
    incoming = request()
    await guard.verify(
        "canon", incoming, SimpleNamespace(subject="reader"), "tenant", "workspace", {"source_id": "source"}
    )
    assert events == [
        ("source-policy", "reader", "tenant", "workspace", "native-workspace", "source"),
        ("native-identity", "source"),
    ]
    assert incoming.state.legacy_source_read_operation is operation
    assert incoming.state.verified_native_workspace_id == "native-workspace"


def test_unqualified_read_families_have_no_compatibility_admission():
    _, policies = source_admission([], object())
    assert policies.resolve("GET", "/api/v1/canon/sources/document") is not None
    assert policies.resolve("GET", "/api/v1/canon/agent/sources/document") is not None
    for path in (
        "/api/v1/canon/sources",
        "/api/v1/canon/knowledge/item/history",
        "/api/v1/canon/ingest-jobs/job/stream",
        "/api/v1/structured/datasets/dataset",
    ):
        assert policies.resolve("GET", path) is None


@pytest.mark.parametrize("query", [b"workspace_id=other", b"source_id=other", b"dataset_id=dataset"])
async def test_policy_context_disagreement_is_rejected_before_identity_work(query):
    events = []
    guard, _ = source_admission(events, object())
    with pytest.raises(AccessDenied):
        await guard.verify(
            "canon",
            request(query),
            SimpleNamespace(subject="reader"),
            "tenant",
            "workspace",
            {"source_id": "source"},
        )
    assert events == []


async def test_source_policy_service_is_required():
    events = []
    guard, _ = source_admission(events, object(), reader_available=False)
    with pytest.raises(AccessDenied) as caught:
        await guard.verify(
            "canon",
            request(),
            SimpleNamespace(subject="reader"),
            "tenant",
            "workspace",
            {"source_id": "source"},
        )
    assert caught.value.code == "LEGACY_SCOPE_DENIED"
    assert events == []


def test_document_owner_policy_preserves_the_complete_local_and_published_union():
    from koinon.integrations.content_sources.read_repository import document_catalog_owners

    lineage = (
        ("local-version", "local-source", None, None),
        ("remote-version", "remote-source", "attempt", "d" * 64),
    )
    imports = (
        (
            "attempt",
            "remote-source",
            "remote-asset",
            "native-workspace",
            "native-source",
            "remote-version",
            "d" * 64,
            "a" * 64,
        ),
    )
    assert document_catalog_owners(lineage, imports, "native-workspace", "native-source") == (
        "local-source",
        "remote-asset",
    )


@pytest.mark.parametrize(
    "lineage,imports",
    [
        ((), ()),
        ((("version", "source", "attempt", "d" * 64),), ()),
        (
            (("version", "source", None, None),),
            (("attempt", "source", "asset", None, None, None, None, None),),
        ),
        (
            (("version", "source", "attempt", "d" * 64),),
            (("attempt", "source", "asset", "workspace", "native", "version", "d" * 64, None),),
        ),
    ],
)
def test_document_owner_policy_requires_complete_publication_evidence(lineage, imports):
    from koinon.integrations.content_sources.read_repository import document_catalog_owners

    with pytest.raises(SourceError, match="unavailable"):
        document_catalog_owners(lineage, imports, "workspace", "native")


async def test_buffered_source_response_uses_the_operation_fence_then_release():
    events = []

    class Operation:
        @asynccontextmanager
        async def read_fence(self):
            events.append("enter")
            yield
            events.append("exit")

        async def release(self):
            events.append("release")

    incoming = request()
    incoming.state.legacy_source_read_operation = Operation()

    async def normal_response(value):
        events.append("response")
        return Response("ok")

    response = await LegacyMembershipFilter._source_response(incoming, normal_response)
    assert response.body == b"ok"
    assert events == ["enter", "response", "exit", "release"]


async def test_source_policy_must_return_a_read_operation():
    events = []
    guard, _ = source_admission(events, None)
    with pytest.raises(AccessDenied) as caught:
        await guard.verify(
            "canon",
            request(),
            SimpleNamespace(subject="reader"),
            "tenant",
            "workspace",
            {"source_id": "source"},
        )
    assert caught.value.code == "LEGACY_SCOPE_DENIED"
    assert all(event[0] != "native-identity" for event in events)
