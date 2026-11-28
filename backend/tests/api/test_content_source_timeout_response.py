# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A consent storage deadline returns actionable guidance through the signed-in HTTP route."""

import asyncio
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from sqlalchemy import text

from koinon.integrations.content_sources.repositories import SourceChallengeRepository
from tests.web.test_content_sources import sources as sources


@pytest.mark.parametrize("sources", [{"database": "postgresql"}], indirect=True)
@pytest.mark.parametrize("operation", ["begin", "complete"])
def test_consent_database_timeout_allows_a_fresh_authorization(sources, monkeypatch, operation):
    root = "/bff/api/v1/tenants/north/content-sources"
    assert sources.get(root + "/connections").status_code == 200
    csrf = {"X-XSRF-TOKEN": unquote(sources.cookies.get("XSRF-TOKEN"))}
    start_url = root + "/authorizations"
    url, body = start_url, {"provider": "google_drive"}
    if operation == "complete":
        started = sources.post(start_url, headers=csrf, json=body)
        assert started.status_code == 201
        challenge = started.json()
        url += "/complete"
        body = {
            "challenge_id": challenge["challenge_id"],
            "state": parse_qs(urlsplit(challenge["authorization_url"]).query)["state"][0],
            "code": "synthetic-test-code",
        }

    bound = SourceChallengeRepository.bound_transaction

    async def expired_transaction(repository):
        await bound(repository)
        session = repository._require_session()
        if operation == "begin":
            async with asyncio.timeout(0):
                await session.execute(text("SELECT 1"))
        else:
            async with session.bind.begin() as blocker:
                await blocker.execute(text("SELECT pg_advisory_xact_lock(1)"))
                await session.execute(text("SET LOCAL statement_timeout = '10ms'"))
                await session.execute(text("SELECT pg_advisory_xact_lock(1)"))

    with monkeypatch.context() as failure:
        failure.setattr(SourceChallengeRepository, "bound_transaction", expired_transaction)
        response = sources.post(url, headers=csrf, json=body)

    assert response.status_code == 503, response.text
    problem = response.json()
    assert problem["code"] == "SOURCE_AUTHORIZATION_TIMEOUT"
    assert "Start a new authorization from Connected sources." in problem["detail"]
    connections = sources.get(root + "/connections").json()["items"]
    assert [row["status"] for row in connections] == (["pending"] if operation == "complete" else [])
    assert sources.post(start_url, headers=csrf, json={"provider": "google_drive"}).status_code == 201
