# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded maintenance work never shares a claim transaction with verification."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from koinon.answers.release_backfill import AnswerReleaseBackfill
from koinon.answers.release_proof_dtos import ReleaseProjectionClaim, ReleaseProjectionCursor
from koinon.answers.release_proofs import ProjectionUnavailable


class Journal:
    def __init__(self, count):
        self.events = []
        self.remaining = count
        self.claim = ReleaseProjectionClaim(
            job_id="job",
            claim_token="claim",
            revision=1,
            claim_until=datetime.now(UTC) + timedelta(seconds=30),
        )
        self.transaction = 0

    @asynccontextmanager
    async def unit(self):
        self.transaction += 1
        self.events.append(("begin", self.transaction))
        yield self
        self.events.append(("commit", self.transaction))

    async def acquire(self, job_id, tenant_id, *, coverage_epoch=None):
        self.events.append(("claim", self.transaction))
        return self.claim

    async def candidates(self, claim, *, limit, prefer_retry=False):
        self.events.append(("candidates", self.transaction))
        if not self.remaining:
            return ()
        return (ReleaseProjectionCursor(created_at=datetime.now(UTC), release_result_id=str(self.remaining)),)

    async def process(self, claim, cursor):
        self.events.append(("verify", self.transaction))
        self.remaining -= 1
        self.claim = claim.model_copy(
            update={"revision": claim.revision + 1, "state": "complete" if not self.remaining else "running"}
        )
        return self.claim, "projected"

    async def coverage(self, claim):
        return SimpleNamespace(
            unresolved_count=0,
            next_retry_at=None,
            capacity_reached=False,
            discovery_complete=not self.remaining,
            coverage_epoch=None,
            ready=False,
            missing_release_ids=(),
            more=False,
        )

    async def rollout_tail(self, claim):
        # The old tail-only algorithm sees nothing after its high water; late earlier keys remain invisible.
        return (), False


class AuditJournal(Journal):
    def __init__(self, *, exhausted=False, restart=False, unresolved=0, timeout=False):
        super().__init__(0)
        self.claim = self.claim.model_copy(update={"state": "complete", "coverage_epoch": "epoch"})
        self.exhausted, self.restart, self.unresolved, self.timeout = exhausted, restart, unresolved, timeout
        self.pages = []
        self.finished = False
        self.missing = ("release",) if unresolved else ()

    async def process(self, claim, cursor):
        pytest.fail("audit must not hydrate or repair retained releases")

    async def begin_audit(self, claim):
        from koinon.answers.release_proof_dtos import ReleaseAuditClaim

        return ReleaseAuditClaim(
            job_id=claim.job_id,
            audit_id="audit",
            audit_token="audit-token",
            revision=1,
            claim_until=claim.claim_until,
            coverage_epoch="epoch",
            schema_sha256="a" * 64,
            integrity_revision=1,
            high_water_created_at=None,
            high_water_release_id=None,
            cursor_created_at=None,
            cursor_release_id=None,
        )

    async def audit_page(self, claim, *, limit):
        from koinon.answers.release_proof_dtos import ReleaseAuditProgress

        self.pages.append(limit)
        if self.timeout:
            raise TimeoutError()
        return ReleaseAuditProgress(
            claim=claim.model_copy(update={"revision": claim.revision + 1}),
            processed=25,
            exhausted=self.exhausted,
            unresolved_count=self.unresolved,
            restart_required=self.restart,
            reason="integrity_changed" if self.restart else "unresolved" if self.unresolved else "pending",
            missing_release_ids=self.missing,
        )

    async def finish_audit(self, claim):
        assert claim.revision == 2, "finish used a stale page claim"
        self.finished = True
        self.events.append(("finish", self.transaction))
        return SimpleNamespace(coverage_epoch="epoch")


async def test_audit_uses_independent_bounded_pages_without_hydration_or_repair():
    journal = AuditJournal()
    report = await AnswerReleaseBackfill(journal.unit, audit=True).run("job")
    assert journal.pages == [25]
    assert not journal.finished
    assert report.processed == 25 and report.projected == 0 and report.state == "coverage_pending"
    assert not report.coverage_ready


@pytest.mark.parametrize("restart,unresolved", [(True, 0), (False, 1)])
async def test_audit_drift_or_unresolved_history_cannot_issue_completion(restart, unresolved):
    journal = AuditJournal(exhausted=True, restart=restart, unresolved=unresolved)
    report = await AnswerReleaseBackfill(journal.unit, audit=True).run("job")
    assert journal.pages == [25] and not journal.finished
    assert report.state != "complete" and not report.coverage_ready


async def test_audit_finishes_only_exact_exhausted_page_and_reports_timeout_as_pending():
    complete = AuditJournal(exhausted=True)
    report = await AnswerReleaseBackfill(complete.unit, audit=True).run("job")
    assert complete.finished and report.coverage_ready and report.state == "complete"
    timeout = AuditJournal(exhausted=True, timeout=True)
    pending = await AnswerReleaseBackfill(timeout.unit, audit=True).run("job")
    assert not timeout.finished and not pending.coverage_ready and pending.state == "coverage_pending"


class RetryJournal(Journal):
    """Stateful journal boundary for the runner's transaction and scheduling behavior."""

    def __init__(self, count, *, always_busy=False):
        super().__init__(count)
        self.new = list(range(1, count + 1))
        self.retries = []
        self.always_busy = always_busy
        self.retry_due = False
        self.attempted = []

    async def candidates(self, claim, *, limit, prefer_retry=False):
        due = self.retries if self.retry_due else []
        values = due if prefer_retry and due or not self.new else self.new
        if not values:
            return ()
        cursor = ReleaseProjectionCursor(
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
            release_result_id=str(values[0]),
        )
        return (cursor.model_copy(update={"is_retry": values is due}),)

    async def process(self, claim, cursor):
        identifier = int(cursor.release_result_id)
        self.attempted.append(identifier)
        self.events.append(("verify", self.transaction))
        if self.always_busy or identifier == 1 and not self.retry_due:
            raise ProjectionUnavailable()
        collection = self.retries if cursor.is_retry else self.new
        collection.remove(identifier)
        self.remaining -= 1
        self.claim = claim.model_copy(
            update={
                "revision": claim.revision + 1,
                "state": "running" if self.new or self.retries else "complete",
            }
        )
        return self.claim, "projected"

    async def blocked(self, claim, cursor):
        return claim.model_copy(update={"state": "blocked"})

    async def defer(self, claim, cursor, *, reason):
        identifier = int(cursor.release_result_id)
        self.events.append(("retry", self.transaction))
        if identifier in self.new:
            self.new.remove(identifier)
        if identifier not in self.retries:
            self.retries.append(identifier)
        self.claim = claim.model_copy(update={"revision": claim.revision + 1, "state": "running"})
        return self.claim

    async def coverage(self, claim):
        return SimpleNamespace(
            unresolved_count=len(self.retries),
            next_retry_at=None,
            capacity_reached=False,
            discovery_complete=not self.new,
            coverage_epoch=None,
            ready=False,
            missing_release_ids=(),
            more=False,
        )


async def test_each_release_gets_a_new_committed_unit_and_batch_stops_at_25():
    journal = Journal(30)
    runner = AnswerReleaseBackfill(journal.unit)
    report = await runner.run("job")
    assert report.processed == 25
    assert report.state == "running"
    assert journal.events[:3] == [("begin", 1), ("claim", 1), ("commit", 1)]
    transactions = [number for event, number in journal.events if event == "verify"]
    assert len(transactions) == len(set(transactions)) == 25
    assert all(number > 1 for number in transactions)
    assert journal.remaining == 5


async def test_monotonic_budget_stops_before_starting_another_candidate():
    journal = Journal(30)
    ticks = iter((0.0, 0.1, 5.0, 5.0))
    runner = AnswerReleaseBackfill(journal.unit, clock=lambda: next(ticks))
    report = await runner.run("job")
    assert report.processed == 1
    assert journal.remaining == 29
    assert report.state == "running"


async def test_busy_candidate_is_retained_while_later_candidate_progresses():
    journal = RetryJournal(2)
    report = await AnswerReleaseBackfill(journal.unit).run("job")
    assert report.processed == 2 and report.projected == 1
    assert report.state == "pending"
    assert journal.attempted == [1, 2] and journal.retries == [1]
    assert report.unresolved == 1
    verify_transaction = next(number for event, number in journal.events if event == "verify")
    retry_transaction = next(number for event, number in journal.events if event == "retry")
    assert retry_transaction != verify_transaction


async def test_failed_candidates_count_toward_attempt_budget():
    journal = RetryJournal(30, always_busy=True)
    report = await AnswerReleaseBackfill(journal.unit).run("job")
    assert report.processed == 25 and report.blocked == 25
    assert journal.attempted == list(range(1, 26))
    assert journal.retries == list(range(1, 26)) and journal.new == list(range(26, 31))


async def test_due_retry_and_new_candidates_alternate_without_starvation():
    journal = RetryJournal(4)
    journal.new = [3, 4]
    journal.retries = [1, 2]
    journal.retry_due = True
    report = await AnswerReleaseBackfill(journal.unit).run("job")
    assert journal.attempted in ([3, 1, 4, 2], [1, 3, 2, 4])
    assert report.state == "complete" and report.projected == 4


async def test_completed_audit_does_not_hide_unprojected_earlier_keys():
    journal = AuditJournal(exhausted=True, unresolved=1)
    journal.missing = ("late-commit-before-high-water",)
    report = await AnswerReleaseBackfill(journal.unit, audit=True).run("audit")
    assert report.state == "pending" and not journal.finished
    assert report.rollout_unprojected == ("late-commit-before-high-water",)
    assert report.unresolved == 1


async def test_audit_reports_completion_only_after_whole_keyspace_coverage():
    journal = AuditJournal(exhausted=True)
    report = await AnswerReleaseBackfill(journal.unit, audit=True).run("audit")
    assert report.state == "complete" and report.rollout_unprojected == ()
    assert report.coverage_ready is True and report.coverage_epoch == "epoch"
    assert [event for event, _ in journal.events][-2:] == ["finish", "commit"]


async def test_completed_audit_retries_timed_out_coverage_without_mutating_candidates():
    journal = AuditJournal(exhausted=True, timeout=True)
    runner = AnswerReleaseBackfill(journal.unit, audit=True)
    pending = await runner.run("audit")
    assert pending.state == "coverage_pending" and pending.processed == 0
    journal.timeout = False
    resumed = await runner.run("audit")
    assert resumed.state == "complete" and resumed.processed == 25
    assert journal.pages == [25, 25]
    assert not any(event in {"verify", "candidates"} for event, _ in journal.events)


async def test_batch_bound_is_causal_when_only_25_limit_changes_to_26(monkeypatch):
    import ast
    import inspect
    import textwrap

    original = AnswerReleaseBackfill.run
    tree = ast.parse(textwrap.dedent(inspect.getsource(original)))
    changed = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and ast.unparse(node) == "processed < 25":
            node.comparators[0] = ast.Constant(value=26)
            changed += 1
    assert changed == 1
    namespace = dict(original.__globals__)
    exec(compile(ast.fix_missing_locations(tree), "<controlled-backfill-limit-mutation>", "exec"), namespace)

    async def assert_bounded():
        journal = Journal(30)
        report = await AnswerReleaseBackfill(journal.unit).run("job")
        assert report.processed <= 25 and journal.remaining >= 5, "batch exceeded 25 releases"

    await assert_bounded()
    with monkeypatch.context() as mutation:
        mutation.setattr(AnswerReleaseBackfill, "run", namespace[original.__name__])
        with pytest.raises(AssertionError, match="batch exceeded 25 releases"):
            await assert_bounded()
    await assert_bounded()
