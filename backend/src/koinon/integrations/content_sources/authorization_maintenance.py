# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded removal of unusable consent secrets, independent of synchronization."""

import asyncio
import logging
from datetime import timedelta
from time import monotonic

from pyfly.container import service
from pyfly.context.conditions import conditional_on_property
from pyfly.data.transaction import Propagation, TransactionTemplate
from pyfly.observability.metrics import MetricsRegistry
from pyfly.scheduling import scheduled

from koinon.integrations.content_sources.repositories import SourceChallengeRepository
from koinon.integrations.content_sources.settings import ContentSourceSettings

logger = logging.getLogger(__name__)


@service(name="content_sources.authorization_maintenance")
@conditional_on_property("koinon.process.role", having_value="worker")
class SourceAuthorizationMaintenance:
    def __init__(self, records: SourceChallengeRepository, settings: ContentSourceSettings):
        settings.authorization_cleanup_options()
        self.records, self.settings = records, settings
        self._busy = asyncio.Lock()
        metrics = MetricsRegistry()
        self._backlog = metrics.gauge(
            "koinon_source_authorization_cleanup_backlog", "Consent rows eligible for secret removal"
        )
        self._lag = metrics.gauge(
            "koinon_source_authorization_cleanup_oldest_lag_seconds", "Oldest expired consent secret age"
        )
        self._duration = metrics.histogram(
            "koinon_source_authorization_cleanup_duration_seconds", "Consent cleanup duration"
        )
        self._failures = metrics.counter(
            "koinon_source_authorization_cleanup_failures_total", "Failed consent cleanup attempts"
        )

        # Each bean owns its schedule; never change another context's decorator metadata.
        async def tick() -> None:
            try:
                await self.cleanup()
            except Exception as error:
                logger.warning(
                    "source_authorization_cleanup_failed", extra={"error_type": type(error).__name__}
                )

        self.tick = scheduled(fixed_delay=timedelta(seconds=settings.authorization_cleanup_interval_seconds))(
            tick
        )

    async def cleanup(self) -> int:
        if self._busy.locked():
            return 0
        async with self._busy:
            started = monotonic()
            # Unknown is distinct from an empty backlog, including during an outage.
            self._backlog.set(float("nan"))
            self._lag.set(float("nan"))
            try:
                async with (
                    asyncio.timeout(5),
                    TransactionTemplate(
                        "primary",
                        name="koinon.content-sources.authorization-cleanup",
                        propagation=Propagation.REQUIRES_NEW,
                        timeout=5,
                        read_only=False,
                        read_from_primary=True,
                    ).transaction(),
                ):
                    await self.records.bound_transaction()
                    changed = await self.records.clear_unusable_secrets(
                        self.settings.authorization_cleanup_batch_size
                    )
                # Telemetry cannot roll back clearing or take its transaction budget.
                try:
                    remaining = 5 - (monotonic() - started)
                    if remaining <= 0:
                        raise TimeoutError
                    async with asyncio.timeout(remaining), TransactionTemplate(
                        "primary",
                        name="koinon.content-sources.authorization-cleanup-observation",
                        propagation=Propagation.REQUIRES_NEW,
                        timeout=remaining,
                        read_only=True,
                        read_from_primary=True,
                    ).transaction():
                        await self.records.bound_transaction(remaining)
                        backlog, lag = await self.records.cleanup_backlog()
                    self._backlog.set(backlog)
                    self._lag.set(lag)
                    if lag > 60:
                        logger.warning("source_authorization_cleanup_overdue")
                except Exception as error:
                    self._failures.inc()
                    logger.warning(
                        "source_authorization_cleanup_observation_failed",
                        extra={"error_type": type(error).__name__},
                    )
                return changed
            except BaseException:
                self._failures.inc()
                raise
            finally:
                self._duration.observe(monotonic() - started)
