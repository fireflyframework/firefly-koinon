# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""One inherited channel checks only its supervisor-selected source lease."""

import os
from types import SimpleNamespace

from koinon.knowledge.bulk.ports import SourceIntakeAdmission


def selected(mapping="mapping"):
    return SourceIntakeAdmission("tenant", "owner", mapping, 1, 2, "run", ("w", "p", "c"), ())


async def test_each_request_requires_a_new_exact_supervisor_decision(monkeypatch):
    from koinon.workers.source_authority import ClaimedSourceAuthority, decision_key, source_authority_channel

    lease = SimpleNamespace(item_id="item", job_id="job", worker_id="worker", attempt=2)
    attempts = []
    admission = selected()

    async def current():
        attempts.append(True)
        return decision_key(admission, lease) if len(attempts) < 3 else None

    async with source_authority_channel(current) as (env, descriptors):
        descriptor = os.dup(descriptors[0])
        monkeypatch.setenv(next(iter(env)), str(descriptor))
        try:
            client = ClaimedSourceAuthority()
            assert await client.permitted(admission, lease)
            assert not await client.permitted(selected("different"), lease)
            assert not await client.permitted(admission, lease)
        finally:
            os.close(descriptor)
    assert len(attempts) == 3


async def test_missing_supervisor_denies_source_execution(monkeypatch):
    from koinon.workers.source_authority import SOURCE_AUTHORITY_FD, ClaimedSourceAuthority

    monkeypatch.delenv(SOURCE_AUTHORITY_FD, raising=False)
    assert not await ClaimedSourceAuthority().permitted(selected(), SimpleNamespace())


def test_child_receives_processing_settings_without_native_provider_secrets(monkeypatch):
    from koinon.knowledge.bulk.worker import claimed_child_environment

    monkeypatch.setenv("FLYCANON_EMBEDDING_DIMENSIONS", "64")
    monkeypatch.setenv("FLYCANON_PII_POLICY", "warn")
    monkeypatch.setenv("FLYQUERY_PII_SCANNER", "regex")
    monkeypatch.setenv("FLYCANON_AZURE_OPENAI_API_KEY", "synthetic")
    monkeypatch.setenv("FLYQUERY_SQL_PASSWORD", "synthetic")
    result = claimed_child_environment()
    assert result["FLYCANON_EMBEDDING_DIMENSIONS"] == "64"
    assert result["FLYCANON_PII_POLICY"] == "warn"
    assert result["FLYQUERY_PII_SCANNER"] == "regex"
    leaked = {"FLYCANON_AZURE_OPENAI_API_KEY", "FLYQUERY_SQL_PASSWORD"}.intersection(result)
    assert not leaked
