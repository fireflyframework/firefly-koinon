# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Dispatch only an identity request; the primary database must confirm the effect."""

from datetime import UTC, datetime, timedelta

from koinon.integrations.content_sources.adoption_work import AdoptionWork
from koinon.integrations.content_sources.sync_execution import SourceRunLease
from koinon.integrations.content_sources.sync_worker import SourceSyncWorker
from koinon.knowledge.bulk.ports import SourceIntakeAdmission, SourceIntakeItem


async def test_worker_does_not_accept_an_unconfirmed_adoption():
    pin = SourceIntakeItem("object", 2, "v1", "observation", "work", 1, 0, "a" * 64)
    admission = SourceIntakeAdmission("tenant", "owner", "mapping", 2, 1, "run", ("w", "p", "f"), (pin,))
    lease = SourceRunLease(
        "tenant",
        "owner",
        "mapping",
        "run",
        "job",
        "worker",
        1,
        2,
        1,
        "policy",
        datetime.now(UTC) + timedelta(minutes=1),
        False,
    )

    class Store:
        confirmed = False

        async def dispatch_route(self, admission, lease):
            return "adoption"

        async def completed_adoption(self, admission, lease):
            return self.confirmed

    class Verifier:
        async def verify_work(self, request):
            assert request == AdoptionWork("tenant", "run", "work", "observation", "worker", 1)
            return "settled"

    store = Store()
    worker = SourceSyncWorker(
        None, None, None, None, None, None, None, None, None, store, adoption=Verifier()
    )
    assert await worker.dispatch(admission, lease) == "unresolved"
    store.confirmed = True
    assert await worker.dispatch(admission, lease) == "acknowledged"
