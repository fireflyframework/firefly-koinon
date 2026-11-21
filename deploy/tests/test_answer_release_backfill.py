# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Maintenance command failures never print credentials or protected driver details."""

import importlib.util
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[1] / "backfill_answer_release_proofs.py"
spec = importlib.util.spec_from_file_location("answer_backfill_cli", PATH)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "sqlite:///test.db",
        "postgresql://postgres@localhost/app",
        "postgresql://koinon_catalog@localhost/app",
    ],
)
def test_maintenance_requires_its_own_postgresql_identity(value):
    with pytest.raises(ValueError):
        cli.connection_url(value)


def test_invalid_connection_error_does_not_echo_input():
    value = "bad-scheme://PRIVATE_CREDENTIAL_CONTENT"
    with pytest.raises(ValueError) as error:
        cli.connection_url(value)
    assert "PRIVATE_CREDENTIAL_CONTENT" not in str(error.value)


def test_driver_failure_is_sanitized_and_returns_nonzero(monkeypatch, capsys):
    async def fail(_args):
        raise RuntimeError("password=PRIVATE_CREDENTIAL protected-answer=PRIVATE_EVIDENCE")

    monkeypatch.setattr(cli, "execute", fail)
    assert cli.main(["--job", "integrity-audit"]) == 1
    output = capsys.readouterr()
    assert "unavailable" in output.out
    assert "PRIVATE_CREDENTIAL" not in output.out + output.err
    assert "PRIVATE_EVIDENCE" not in output.out + output.err


def test_unfinished_job_never_reports_success(monkeypatch, capsys):
    async def unfinished(_args):
        return {"state": "running", "processed": 25, "endpoint_enabled": False}

    monkeypatch.setattr(cli, "execute", unfinished)
    assert cli.main(["--job", "resume-me"]) == 2
    assert '"endpoint_enabled": false' in capsys.readouterr().out


def test_explicit_coverage_epoch_is_forwarded_without_activating_endpoint(monkeypatch, capsys):
    observed = []

    async def completed(args):
        observed.append((args.job, args.coverage_epoch))
        return {"state": "complete", "coverage_ready": True, "endpoint_enabled": False}

    monkeypatch.setattr(cli, "execute", completed)
    assert cli.main(["--job", "post-cutover", "--coverage-epoch", "epoch"]) == 0
    assert observed == [("post-cutover", "epoch")]
    assert '"endpoint_enabled": false' in capsys.readouterr().out


@pytest.mark.asyncio
async def test_audit_uses_completed_discovery_identity_and_disposes_connection(
    monkeypatch,
):
    from types import SimpleNamespace

    from koinon.answers.release_backfill import BackfillReport

    jobs, disposed = set(), []

    class Engine:
        async def dispose(self):
            disposed.append(True)

    class Runner:
        def __init__(self, audit):
            self.audit = audit

        async def run(self, job_id, **_kwargs):
            if not self.audit:
                jobs.add(job_id)
            ready = self.audit and job_id in jobs
            return BackfillReport(
                job_id,
                "complete" if ready or not self.audit else "coverage_pending",
                0,
                0,
                0,
                0,
                0,
                0,
                coverage_ready=ready,
            )

    monkeypatch.setenv(
        "KOINON_ANSWER_MAINTENANCE_DATABASE_URL",
        "postgresql://maintenance@localhost/app",
    )
    monkeypatch.setattr(cli, "create_async_engine", lambda *_args, **_kwargs: Engine())
    monkeypatch.setattr(cli, "async_sessionmaker", lambda engine: engine)
    monkeypatch.setattr(cli.AnswerReleaseBackfill, "for_database", lambda *_args, audit: Runner(audit))
    args = SimpleNamespace(job="retained", tenant="tenant", coverage_epoch="epoch", audit=False)
    await cli.execute(args)
    args.audit = True
    report = await cli.execute(args)
    assert report["state"] == "complete" and report["coverage_ready"]
    assert report["endpoint_enabled"] is False and disposed == [True, True]
