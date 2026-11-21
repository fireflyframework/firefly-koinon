# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Recorded reads preserve exact selectors and reject caller-supplied authority."""

import json

import httpx
import pytest
from pydantic import ValidationError


def test_recorded_selector_discriminator_and_required_explicit_share_choices():
    from koinon_sdk.recorded_evidence import RecordedDocumentReadInput

    base = {
        "source_reference_id": "source",
        "context": {
            "kind": "share",
            "share_id": "share",
            "message_ids": ["message"],
            "expected_revision": "a" * 64,
            "reader_source_connections": None,
        },
    }
    value = RecordedDocumentReadInput.model_validate(base)
    assert value.context.kind == "share"
    assert value.model_dump()["context"]["reader_source_connections"] is None
    for changes in (
        {"kind": "other"},
        {"message_ids": ["message", "message"]},
        {"source_grant": "forbidden"},
        {
            "reader_source_connections": [
                {"provider": "google_drive", "connection_id": "one"},
                {"provider": "google_drive", "connection_id": "two"},
            ]
        },
    ):
        with pytest.raises(ValidationError):
            RecordedDocumentReadInput.model_validate({**base, "context": {**base["context"], **changes}})
    del base["context"]["reader_source_connections"]
    with pytest.raises(ValidationError):
        RecordedDocumentReadInput.model_validate(base)


async def test_recorded_document_read_uses_exact_context_and_private_post():
    from koinon_sdk import KoinonClient
    from koinon_sdk.recorded_evidence import RecordedDocumentReadInput

    requests = []
    result = dict(
        document_id="document",
        catalog_source_id="catalog",
        native_source_id="native",
        source_version_id="version",
        extraction_id="extraction",
        source_part_id="part",
        kind="chunk",
        sha256="a" * 64,
        text="recorded text",
        page_basis="recorded_loader",
        raw_sha256="b" * 64,
        normalized_sha256="c" * 64,
        input_sha256="d" * 64,
    )

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json=result)

    payload = {
        "source_reference_id": "source",
        "context": {
            "kind": "run",
            "run_id": "run",
            "message_id": "message",
        },
    }
    async with KoinonClient(
        "https://example.test/api/v1", token_provider=lambda: "inert", transport=httpx.MockTransport(handle)
    ) as client:
        response = await client.read_recorded_document(
            "tenant/a", RecordedDocumentReadInput.model_validate(payload)
        )
    assert response.text == "recorded text"
    assert len(requests) == 1 and requests[0].method == "POST"
    assert requests[0].url.raw_path == b"/api/v1/tenants/tenant%2Fa/evidence/recorded-document/read"
    assert json.loads(requests[0].content) == payload
