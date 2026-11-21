# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded offline integrity projection using isolated maintenance credentials."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from koinon.answers.configuration import AnswerProofProcess, verify_process_role
from koinon.answers.release_proof_repository import AnswerReleaseProofRepository
from koinon.answers.release_proofs import (
    InvalidRetainedRelease,
    ProjectionUnavailable,
    _CaptureBudget,
    _memory_verification_scope,
    _require_memory_repository,
    _verified_memory,
    verify_persisted_release,
)


@dataclass(frozen=True)
class BackfillReport:
    job_id: str
    state: str
    processed: int
    projected: int
    invalid: int
    blocked: int
    elapsed_seconds: float
    retry_after_seconds: int
    classifications: tuple[dict, ...] = ()
    rollout_unprojected: tuple[str, ...] = ()
    rollout_more: bool = False
    unresolved: int | None = None
    coverage_epoch: str | None = None
    coverage_ready: bool = False


class MaintenanceUnit:
    def __init__(self, session, *, audit=False):
        self.session = session
        self.repository = AnswerReleaseProofRepository(session=session)
        self.audit = audit
        self.classification = None
        self.task = asyncio.current_task()
        self.transaction = session.get_transaction()
        self.active = True
        self.verification_reserved = False
        self.body_budget = _CaptureBudget()

    async def acquire(self, job_id, tenant_id, *, coverage_epoch=None):
        if self.audit:
            return await self.repository.completed_claim_for_audit(job_id, tenant_id, coverage_epoch)
        return await self.repository.claim(
            job_id, claim_token=uuid4().hex, tenant_id=tenant_id, coverage_epoch=coverage_epoch
        )

    async def candidates(self, claim, *, limit, prefer_retry=False):
        return await self.repository.candidates(claim, limit=limit, prefer_retry=prefer_retry)

    async def defer(self, claim, cursor, *, reason):
        return await self.repository.defer(claim, cursor, reason=reason)

    async def coverage(self, claim):
        return await self.repository.coverage(claim)

    async def begin_audit(self, claim):
        return await self.repository.begin_audit(claim)

    async def audit_page(self, claim, *, limit):
        return await self.repository.audit_page(claim, limit=limit)

    async def finish_audit(self, claim):
        return await self.repository.finish_audit(claim)

    async def process(self, claim, cursor):
        if self.audit:
            raise ProjectionUnavailable()
        # Restricted SQL preparation acquires canonical/source fences before retained chat parents.
        _require_memory_repository(self.repository)
        before = await self.repository.prepare_memory_capture(cursor.release_result_id, claim=claim)
        capture = await self.repository.prepare_backfill(claim, cursor.release_result_id)
        try:
            await verify_persisted_release(
                self.session,
                capture,
                release_id=cursor.release_result_id,
                budget=self.body_budget,
            )
        except InvalidRetainedRelease:
            self.classification = "invalid_retained_binding"
            return await self.repository.checkpoint(claim, cursor, outcome="invalid"), "invalid"
        if capture is None:
            raise ProjectionUnavailable()
        already = await self.session.scalar(
            text(
                "SELECT EXISTS(SELECT FROM public.koinon_answer_release_proofs "
                "WHERE release_result_id=:release AND projection_version=1)"
            ),
            {"release": cursor.release_result_id},
        )
        from koinon.assistants.memory.integrity import discard_verified_memory_capture

        async with _memory_verification_scope(self.session, capture, maintenance=(self, claim)) as permit:
            verified = await _verified_memory(
                self.repository,
                self.session,
                capture,
                before,
                permit,
                self.body_budget,
            )
            try:
                await self.repository.backfill(
                    capture, job_id=claim.job_id, claim_token=claim.claim_token, job_revision=claim.revision
                )
                await self.repository.publish_memory_capture(verified)
            finally:
                discard_verified_memory_capture(verified)
        self.classification = "verified" if capture.header.provenance_complete else "provenance_incomplete"
        outcome = (
            "provenance_incomplete"
            if not capture.header.provenance_complete
            else "already_present"
            if already
            else "projected"
        )
        return await self.repository.checkpoint(claim, cursor, outcome=outcome), outcome


class AnswerReleaseBackfill:
    def __init__(self, unit_factory, *, clock=monotonic, audit=False):
        self.unit_factory = unit_factory
        self.clock = clock
        self.audit = audit

    @classmethod
    def for_database(cls, session_factory, username, *, audit=False):
        @asynccontextmanager
        async def unit():
            async with session_factory() as session, session.begin():
                # SET LOCAL precedes preparation: setting a function-local timeout is too late.
                await session.execute(text("SET LOCAL lock_timeout = '1s'"))
                await session.execute(text("SET LOCAL statement_timeout = '5s'"))
                await verify_process_role(session, AnswerProofProcess("maintenance", username))
                value = MaintenanceUnit(session, audit=audit)
                try:
                    yield value
                finally:
                    value.active = False

        return cls(unit, audit=audit)

    async def run(self, job_id, *, tenant_id=None, coverage_epoch=None):
        start = self.clock()
        async with asyncio.timeout(5):
            async with self.unit_factory() as unit:
                claim = await unit.acquire(job_id, tenant_id, coverage_epoch=coverage_epoch)
        if self.audit:
            if claim is None:
                return BackfillReport(
                    job_id=job_id,
                    state="coverage_pending",
                    processed=0,
                    projected=0,
                    invalid=0,
                    blocked=0,
                    elapsed_seconds=round(self.clock() - start, 6),
                    retry_after_seconds=30,
                    coverage_epoch=coverage_epoch,
                )
            return await self._audit(claim, start)
        processed = projected = invalid = blocked = 0
        classifications = []
        prefer_retry = False
        body_budget = _CaptureBudget()
        while claim.state != "complete" and processed < 25 and not body_budget.exhausted:
            remaining = 5 - (self.clock() - start)
            if remaining <= 0:
                break
            cursor = None
            try:
                async with asyncio.timeout(remaining):
                    async with self.unit_factory() as unit:
                        candidates = await unit.candidates(claim, limit=1, prefer_retry=prefer_retry)
                        if not candidates:
                            break
                        cursor = candidates[0]
                        processed += 1
                        prefer_retry = not cursor.is_retry
                        unit.body_budget = body_budget
                        claim, outcome = await unit.process(claim, cursor)
            except TimeoutError:
                # Cancellation rolls back this candidate; its committed cursor remains unchanged.
                break
            except (DBAPIError, ProjectionUnavailable) as error:
                if cursor is None:
                    raise
                blocked += 1
                # The failed candidate unit has rolled back before its durable retry transaction.
                remaining = 5 - (self.clock() - start)
                if remaining <= 0:
                    break
                try:
                    async with asyncio.timeout(remaining):
                        async with self.unit_factory() as unit:
                            claim = await unit.defer(
                                claim,
                                cursor,
                                reason="database_unavailable"
                                if isinstance(error, DBAPIError)
                                else "projection_unavailable",
                            )
                except TimeoutError:
                    break
                outcome = "pending"
            projected += outcome == "projected"
            invalid += outcome == "invalid"
            classifications.append(
                {
                    "release_result_id": cursor.release_result_id,
                    "classification": getattr(unit, "classification", None) or outcome,
                }
            )
        state = claim.state
        tail, more = (), False
        unresolved, coverage_epoch, ready = None, claim.coverage_epoch, False
        remaining = 5 - (self.clock() - start)
        if remaining <= 0:
            state = "coverage_pending" if state == "complete" else state
        else:
            try:
                async with asyncio.timeout(remaining):
                    async with self.unit_factory() as unit:
                        coverage = await unit.coverage(claim)
                unresolved, coverage_epoch, ready = (
                    coverage.unresolved_count,
                    coverage.coverage_epoch,
                    coverage.ready,
                )
                tail, more = coverage.missing_release_ids, coverage.more
                if coverage.capacity_reached:
                    state = "retry_capacity"
                elif unresolved:
                    state = "pending"
                elif self.audit and not ready:
                    state = "coverage_pending"
                elif coverage.discovery_complete:
                    state = "complete"
            except (TimeoutError, DBAPIError, ProjectionUnavailable):
                state = "coverage_pending"
        return BackfillReport(
            job_id,
            state,
            processed,
            projected,
            invalid,
            blocked,
            round(5 - remaining if remaining <= 0 else self.clock() - start, 6),
            0 if state == "complete" else 30,
            tuple(classifications),
            tail,
            more,
            unresolved,
            coverage_epoch,
            ready,
        )

    async def _audit(self, claim, start):
        """Audit one bounded page in its own journal, without loading or repairing history."""
        processed, unresolved, missing, ready = 0, None, (), False
        state = "coverage_pending"
        try:
            async with asyncio.timeout(max(0, 5 - (self.clock() - start))):
                async with self.unit_factory() as unit:
                    audit = await unit.begin_audit(claim)
                if audit is not None:
                    async with self.unit_factory() as unit:
                        page = await unit.audit_page(audit, limit=25)
                    processed, unresolved, missing = (
                        page.processed,
                        page.unresolved_count,
                        page.missing_release_ids,
                    )
                    if page.restart_required:
                        state = "audit_restart_required"
                    elif unresolved:
                        state = "pending"
                    elif page.exhausted:
                        async with self.unit_factory() as unit:
                            certificate = await unit.finish_audit(page.claim)
                        ready = certificate is not None
                        state = "complete" if ready else "coverage_pending"
        except (TimeoutError, DBAPIError, ProjectionUnavailable):
            state = "coverage_pending"
        return BackfillReport(
            job_id=claim.job_id,
            state=state,
            processed=processed,
            projected=0,
            invalid=0,
            blocked=0,
            elapsed_seconds=round(self.clock() - start, 6),
            retry_after_seconds=0 if ready else 30,
            rollout_unprojected=missing,
            unresolved=unresolved,
            coverage_epoch=claim.coverage_epoch,
            coverage_ready=ready,
        )
