# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import json

import httpx

from koinon_sdk import KoinonClient


async def test_exclusion_helpers_keep_proposed_review_and_accepted_mapping_paths_distinct():
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "item_id": "folder",
                        "name": "Current folder",
                        "kind": "folder",
                        "relative_path": ["Current folder"],
                    }
                ],
                "next_cursor": "next",
            },
        )

    async with KoinonClient(
        "https://example.test/api/v1", token_provider=lambda: "inert", transport=httpx.MockTransport(handle)
    ) as client:
        reviewed = await client.source_review_excluded_items(
            "tenant/a", "review/a", limit=3, cursor="previous"
        )
        accepted = await client.source_mapping_excluded_items("tenant/a", "mapping/a", limit=4)
    assert reviewed.items[0].name == accepted.items[0].name == "Current folder"
    assert (
        requests[0].url.raw_path
        == b"/api/v1/tenants/tenant%2Fa/content-sources/mapping-reviews/review%2Fa/"
        b"excluded-items?limit=3&cursor=previous"
    )
    assert requests[1].url.path.endswith("/mappings/mapping/a/excluded-items")


async def test_owned_preparation_recovery_paths_and_safe_metadata():
    from koinon_sdk.source_validation import SourceMappingValidationAbandonInput

    requests = []
    summary = dict(
        validation_id="e566eaf1-7b29-4812-bddf-a44aa2a377cf",
        revision=4,
        state="cleaning",
        created_at="2026-11-13T00:00:00Z",
        expires_at="2026-11-13T01:00:00Z",
        can_resume=False,
        can_abandon=False,
        same_session=False,
        recovery_reason="cleaning",
    )

    def handle(request):
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "items": [summary],
                    "next_cursor": None,
                    "limits": {
                        "max_active_per_owner": 2,
                        "max_scan_items": 100,
                        "max_lifetime_seconds": 3600,
                        "lifetime_limited_by_session": True,
                    },
                },
            )
        return httpx.Response(200, json=summary)

    async with KoinonClient(
        "https://example.test/api/v1",
        token_provider=lambda: "inert",
        transport=httpx.MockTransport(handle),
    ) as client:
        page = await client.source_preparations("tenant/a", limit=7, cursor="cursor")
        result = await client.discard_source_preparation(
            "tenant/a",
            "record/a",
            SourceMappingValidationAbandonInput(expected_revision=3),
        )
    assert page.items[0] == result and result.recovery_reason == "cleaning"
    assert (
        requests[0].url.raw_path
        == b"/api/v1/tenants/tenant%2Fa/content-sources/mapping-validations?limit=7&cursor=cursor"
    )
    assert (
        requests[1].url.raw_path
        == b"/api/v1/tenants/tenant%2Fa/content-sources/mapping-validations/record%2Fa/discard"
    )
    assert json.loads(requests[1].content) == {"expected_revision": 3}


async def test_owner_source_helpers_preserve_pagination_revision_and_no_consent_shortcut():
    requests = []
    connection = dict(
        id="connection",
        provider="google_drive",
        status="disconnected",
        revision=3,
        account=None,
        synchronization_available=False,
    )

    def handle(request):
        requests.append(request)
        if request.url.path.endswith("/connections"):
            return httpx.Response(
                200, json={"items": [connection], "next_cursor": "next", "synchronization_available": False}
            )
        return httpx.Response(200, json=connection)

    async with KoinonClient(
        "https://brain.invalid/api/v1", token_provider=lambda: "inert", transport=httpx.MockTransport(handle)
    ) as client:
        page = await client.source_connections("north/office", cursor="previous", limit=2)
        assert page.next_cursor == "next" and page.items[0].id == "connection"
        from koinon_sdk.content_sources import SourceConnectionRevision

        result = await client.disconnect_source_connection(
            "north/office", "connection", SourceConnectionRevision(expected_revision=2)
        )
        assert result.status == "disconnected" and result.revision == 3
        assert not hasattr(client, "begin_source_authorization")
    assert requests[0].url.raw_path.startswith(b"/api/v1/tenants/north%2Foffice/content-sources/connections?")
    assert dict(requests[0].url.params) == {"cursor": "previous", "limit": "2"}
    assert requests[1].method == "POST" and json.loads(requests[1].content) == {"expected_revision": 2}
    assert len(requests) == 2
