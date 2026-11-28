# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A worker can renew its lease while the source provider verifies an answer."""

from datetime import timedelta

import pytest
from pyfly.kernel import ConflictException
from sqlalchemy import update
from test_memory_authority_postgres import pg_assistants as pg_assistants
from test_source_history_postgres import reader_repositories as reader_repositories
from test_source_history_postgres import running_imported

from koinon.assistants.entities import ChatRun
from koinon.assistants.execution import AssistantExecutor
from koinon.assistants.lifecycle import timestamp
from koinon.assistants.queue import AssistantQueue
from koinon.integrations.content_sources.errors import SourceError

pytestmark = [
    pytest.mark.integration,
    pytest.mark.parametrize("pg_assistants", [{"retained_source": True}], indirect=True),
]


@pytest.mark.parametrize("change", ["renew", "shorten", "expire", "owner", "attempt"])
async def test_worker_authority_during_remote_source_check(pg_assistants, monkeypatch, change):
    service, run, _, remote, sessions, context = await running_imported(pg_assistants, monkeypatch)
    original_deadline = timestamp() + timedelta(seconds=30)
    async with sessions.begin() as session:
        await session.execute(
            update(ChatRun).where(ChatRun.id == run.id).values(lease_until=original_deadline)
        )

    check = remote.check

    async def change_while_checking(*args):
        monkeypatch.setattr(remote, "check", check)
        if change == "renew":
            await AssistantQueue(service).heartbeat(run.id, "source-worker")
        else:
            values = {
                "shorten": {"lease_until": original_deadline - timedelta(seconds=5)},
                "expire": {"lease_until": timestamp() - timedelta(seconds=1)},
                "owner": {"worker_id": "another-worker"},
                "attempt": {"attempts": ChatRun.attempts + 1},
            }
            async with sessions.begin() as session:
                await session.execute(update(ChatRun).where(ChatRun.id == run.id).values(**values[change]))
        return await check(*args)

    monkeypatch.setattr(remote, "check", change_while_checking)
    authority = context.get_bean(AssistantExecutor).authority
    if change == "renew":
        current, _, _, _ = await authority(run.id, "source-worker")
        assert current.id == run.id
        assert current.lease_until > original_deadline
    elif change in {"expire", "owner"}:
        with pytest.raises(ConflictException) as exc:
            await authority(run.id, "source-worker")
        assert exc.value.code == "RUN_LEASE_LOST"
    else:
        with pytest.raises(SourceError, match="authority_changed"):
            await authority(run.id, "source-worker")
