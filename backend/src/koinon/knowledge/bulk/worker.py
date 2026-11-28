# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Existing durable jobs with one owned process per file; timeout never means replay permission."""

import argparse
import asyncio
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import nullcontext, suppress
from datetime import datetime, timedelta
from typing import Protocol
from uuid import uuid4

import psutil
from pyfly.container import Provider, service
from pyfly.kernel import ConflictException
from pyfly.scheduling import scheduled

from koinon.knowledge.bulk.entities import now
from koinon.knowledge.bulk.queue import BulkLease, BulkQueue
from koinon.knowledge.bulk.settings import BulkSettings
from koinon.operations.configuration import claimed_child_environment as claimed_child_environment
from koinon.workers.admission import WorkAdmission


def prepare_standalone_supervisor() -> None:
    """Own the dedicated CLI process; native environment overrides outrank file configuration."""
    from koinon.operations.process import manual_consumer_environment

    os.environ.update(manual_consumer_environment("supervisor"))


def claimed_child_configuration(values, *, role="claimed"):
    from copy import deepcopy

    result = deepcopy(values)
    result.setdefault("koinon", {}).setdefault("process", {})["role"] = role
    result["koinon"].setdefault("knowledge", {}).setdefault("bulk", {}).update(
        worker_enabled=False, query_worker_enabled=False
    )
    result.setdefault("pyfly", {}).setdefault("scheduling", {})["enabled"] = False
    return result


def arm_child_deadline(seconds: int) -> None:
    if os.name != "posix" or type(seconds) is not int or not 1 <= seconds <= 240:
        raise ValueError("Claimed bulk children require a POSIX kernel deadline from 1 to 240 seconds")
    # A kernel default action also stops blocked native parsing after the parent exits.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.setitimer(signal.ITIMER_REAL, seconds)


class ProcessLease(Protocol):
    @property
    def item_id(self) -> str: ...
    @property
    def worker_id(self) -> str: ...
    @property
    def attempt(self) -> int: ...
    @property
    def expires_at(self) -> datetime | None: ...


class ProcessQueue[Lease: ProcessLease](Protocol):
    async def claim(self, worker_id: str) -> Lease | None: ...
    async def check(self, lease: Lease) -> None: ...
    async def failed(self, lease: Lease, *, code: str, unknown: bool) -> None: ...


def child_deadline_seconds(lease: ProcessLease, settings: BulkSettings) -> int:
    if lease.expires_at is None or lease.expires_at.tzinfo is None:
        return 0
    remaining = int((lease.expires_at - now()).total_seconds()) - 60
    return max(0, min(settings.processing_timeout_seconds, remaining))


_CHILD_TERM_GRACE_SECONDS = 15


def record_owned_session(process):
    # Only call immediately after our Popen(start_new_session=True), before any reap.
    process._koinon_owned_session_pid = process.pid
    return process


def _owned_child_exit(process):
    if os.name != "posix" or not hasattr(os, "WNOWAIT") or process.returncode is not None:
        raise RuntimeError("Unreaped child ownership is required before group cleanup")
    try:
        status = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        if status is None:
            try:
                if os.getpgid(process.pid) != process.pid or os.getsid(process.pid) != process.pid:
                    raise RuntimeError("Child session ownership changed")
            except ProcessLookupError:
                # Exit can hide process identity before its wait status is ready. A successful
                # nonreaping observation still proves this child reserves its spawn-owned PID.
                status = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                if getattr(process, "_koinon_owned_session_pid", None) != process.pid:
                    raise RuntimeError("Exiting child requires its spawn-time session ownership") from None
            else:
                record_owned_session(process)
        elif getattr(process, "_koinon_owned_session_pid", None) != process.pid:
            raise RuntimeError("Exited child requires its spawn-time session ownership")
        return status
    except (ChildProcessError, ProcessLookupError):
        raise RuntimeError("Unreaped child ownership was lost") from None


def _owned_group_live(process):
    _owned_child_exit(process)
    for member in psutil.process_iter(["pid", "status"]):
        try:
            if (
                member.info["status"] not in {psutil.STATUS_ZOMBIE, psutil.STATUS_DEAD}
                and os.getpgid(member.pid) == process.pid
                and os.getsid(member.pid) == process.pid
            ):
                return True
        except (ProcessLookupError, psutil.NoSuchProcess):
            continue
    return False


def stop_owned_child(process, *, signal_group=os.killpg) -> None:
    # WNOWAIT keeps our child PID reserved until every live session/group member stops.
    # Never poll()/wait() first: reaping the leader would permit group-ID reuse.
    _owned_child_exit(process)
    if _owned_group_live(process):
        _owned_child_exit(process)
        with suppress(ProcessLookupError):
            signal_group(process.pid, signal.SIGTERM)
        deadline = time.monotonic() + _CHILD_TERM_GRACE_SECONDS
        while _owned_group_live(process) and time.monotonic() < deadline:
            time.sleep(0.05)
        if _owned_group_live(process):
            _owned_child_exit(process)
            with suppress(ProcessLookupError):
                signal_group(process.pid, signal.SIGKILL)
        while _owned_group_live(process):
            time.sleep(0.05)
    process.wait(timeout=5)


async def wait_owned_child(process) -> int:
    while True:
        status = _owned_child_exit(process)
        if status is not None:
            return status.si_status if status.si_code == os.CLD_EXITED else -status.si_status
        await asyncio.sleep(0.1)


class ClaimedFileProfileCheck(Protocol):
    async def check(self, environment: dict[str, str]) -> None: ...


class ProcessSupervisor[Lease: ProcessLease]:
    def __init__(
        self,
        queue: ProcessQueue[Lease],
        settings: BulkSettings,
        admission: WorkAdmission,
        *,
        module: str,
        prefix: str,
        enabled: Callable[[], bool],
        profile_check: Provider[ClaimedFileProfileCheck | None] | None = None,
    ):
        self.queue, self.settings = queue, settings
        self.admission = admission
        self.module, self.enabled = module, enabled
        self._profile_check = profile_check
        self.worker_id = prefix + uuid4().hex
        self._busy = asyncio.Lock()
        self._child_environment: dict[str, str] | None = None

    def execution_environment(self) -> dict[str, str]:
        if self._child_environment is None:
            self._child_environment = claimed_child_environment()
        return self._child_environment

    @scheduled(fixed_delay=timedelta(seconds=1))
    async def tick(self) -> None:
        if not self.enabled() or self._busy.locked():
            return
        async with self._busy:
            check = self._profile_check.get() if self._profile_check is not None else None
            if check is not None:
                self._child_environment = claimed_child_environment()
                await check.check(self._child_environment)
            else:
                self.execution_environment()
            async with self.admission.hold("bulk"):
                lease = await self.queue.claim(self.worker_id)
                if lease is not None:
                    await self.supervise(lease)

    async def supervise(self, lease: Lease) -> None:
        self.settings.validate()
        await self.queue.check(lease)
        deadline = child_deadline_seconds(lease, self.settings)
        expiry = lease.expires_at
        if deadline <= 0 or expiry is None:
            await self._unknown(lease, "BULK_LEASE_WINDOW_EXHAUSTED")
            return
        command = [
            sys.executable,
            "-I",
            "-B",
            "-m",
            self.module,
            "--claimed-item",
            lease.item_id,
            "--worker",
            lease.worker_id,
            "--attempt",
            str(lease.attempt),
            "--deadline-seconds",
            str(deadline),
            "--lease-expires-at",
            expiry.isoformat(),
        ]
        async with self._authority_channel(lease) as (extra_environment, descriptors):
            try:
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    env={**self.execution_environment(), **extra_environment},
                    pass_fds=descriptors,
                )
            except (OSError, ValueError):
                await self._unknown(lease, "BULK_CHILD_START_FAILED", unknown=False)
                return
            await self._monitor(lease, process)

    def _authority_channel(self, lease):
        return nullcontext(({}, ()))

    async def _monitor(self, lease, process):
        record_owned_session(process)
        failure = None
        try:
            async with asyncio.timeout(child_deadline_seconds(lease, self.settings)):
                await wait_owned_child(process)
        except BaseException as error:
            failure = error
        cleanup = asyncio.create_task(asyncio.to_thread(stop_owned_child, process))
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError as error:
                failure = failure or error
        try:
            cleanup.result()
        except BaseException:
            self.admission.close_workers()
            raise
        if failure is not None:
            await self._unknown(lease, "BULK_WORKER_STOPPED")
            if isinstance(failure, TimeoutError):
                return
            raise failure
        await self._unknown(lease, "BULK_CHILD_OUTCOME_UNCONFIRMED")

    async def _unknown(self, lease: Lease, code: str, *, unknown: bool = True) -> None:
        try:
            await self.queue.failed(lease, code=code, unknown=unknown)
        except ConflictException as error:
            if error.code != "BULK_LEASE_LOST":
                raise


@service(name="knowledge.bulk.worker")
class BulkWorker(ProcessSupervisor[BulkLease]):
    def __init__(
        self,
        queue: BulkQueue,
        settings: BulkSettings,
        admission: WorkAdmission,
        profile_check: Provider[ClaimedFileProfileCheck | None] | None = None,
    ):
        self._file_queue = queue
        super().__init__(
            queue,
            settings,
            admission,
            module="koinon.knowledge.bulk.worker",
            prefix="bulk-",
            profile_check=profile_check,
            enabled=lambda: settings.worker_enabled,
        )

    def _authority_channel(self, lease):
        from koinon.workers.source_authority import decision_key, source_authority_channel

        async def current():
            async with self._file_queue.publication(lease) as admission:
                return decision_key(admission, lease) if admission is not None else None

        return source_authority_channel(current)


async def run_worker(
    item_id: str | None = None,
    worker_id: str | None = None,
    attempt: int | None = None,
    deadline_seconds: int | None = None,
    lease_expires_at: str | None = None,
) -> None:
    expiry: datetime | None = None
    if item_id is not None:
        if (
            worker_id is None
            or attempt is None
            or attempt < 1
            or deadline_seconds is None
            or lease_expires_at is None
        ):
            raise ValueError("Exact claimed worker, generation and deadline required")
        expiry = datetime.fromisoformat(lease_expires_at)
        if expiry.tzinfo is None:
            raise ValueError("Exact timezone-aware lease deadline required")
        remaining = int((expiry - now()).total_seconds()) - 60
        arm_child_deadline(min(deadline_seconds, remaining))
    elif (
        worker_id is not None
        or attempt is not None
        or deadline_seconds is not None
        or lease_expires_at is not None
    ):
        raise ValueError("Child selectors require an exact claimed item")
    from koinon.app import create_application
    from koinon.knowledge.bulk.execution import BulkExecutor
    from koinon.operations.configuration import environment_configuration

    role = "claimed" if item_id is not None else "supervisor"
    values = claimed_child_configuration(environment_configuration(), role=role)
    app = create_application(values, role=role)
    context = app.state.context
    await context.start()
    try:
        queue = context.get_bean(BulkQueue)
        if item_id is not None:
            if worker_id is None or attempt is None or attempt < 1:
                raise ValueError("Exact claimed worker attempt required")
            from koinon.knowledge.bulk.ports import claimed_file_execution

            with claimed_file_execution(item_id, worker_id, attempt):
                lease = await queue.load_claimed(item_id, worker_id, attempt)
                if expiry is None or lease.expires_at != expiry:
                    raise ValueError("Claimed child deadline differs from its durable lease")
                await context.get_bean(BulkExecutor).execute(lease)
        else:
            from koinon.knowledge.bulk.worker import BulkWorker as ManagedBulkWorker

            worker = context.get_bean(ManagedBulkWorker)
            worker.settings.worker_enabled = True
            while True:
                await worker.tick()
                await asyncio.sleep(0.5)
    finally:
        await context.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--claimed-item")
    parser.add_argument("--worker")
    parser.add_argument("--attempt", type=int)
    parser.add_argument("--deadline-seconds", type=int)
    parser.add_argument("--lease-expires-at")
    args = parser.parse_args()
    if args.claimed_item is None:
        prepare_standalone_supervisor()
    with suppress(KeyboardInterrupt):
        asyncio.run(
            run_worker(
                args.claimed_item, args.worker, args.attempt, args.deadline_seconds, args.lease_expires_at
            )
        )
