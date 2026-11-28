# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AbstractContextManager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from koinon.knowledge.bulk.dtos import BulkDestination, NativeFailureProof

_claimed_file: ContextVar[tuple[str, str, int] | None] = ContextVar("claimed_file", default=None)


@contextmanager
def claimed_file_execution(item: str, worker: str, attempt: int):
    token = _claimed_file.set((item, worker, attempt))
    try:
        yield
    finally:
        _claimed_file.reset(token)


def current_claimed_file() -> tuple[str, str, int] | None:
    return _claimed_file.get()


INTAKE_CAPACITY_CODES = frozenset(
    {
        "BULK_BATCH_LIMIT",
        "BULK_HISTORY_LIMIT",
        "BULK_QUOTA_EXCEEDED",
        "BULK_RETAINED_ITEM_LIMIT",
    }
)


@dataclass(frozen=True, slots=True)
class IntakeUsage:
    charged_batches: int
    active_tenant_batches: int
    active_subject_batches: int
    retained_items: int
    retained_item_limit: int


class SourceBatchSettlement(Protocol):
    async def settle_source_batch(
        self, tenant: str, batch_id: str, attempt_id: str, acknowledgement_sha256: str
    ) -> bool: ...


class ReceiptPublicationBusy(Exception):
    """An ordinary native commit could not yet be published to the primary catalog."""

    code = "BULK_RECEIPT_BUSY"


@dataclass(frozen=True)
class BulkLease:
    job_id: str
    item_id: str
    batch_id: str
    tenant_id: str
    subject: str
    token_id: str | None
    worker_id: str
    attempt: int
    source_id: str
    asset_id: str
    filename: str
    size_bytes: int
    sha256: str
    mode: str
    destination: BulkDestination
    expires_at: datetime | None = None
    recovery_operation: str | None = None
    attempt_started_at: datetime | None = None
    recovery_failure: NativeFailureProof | None = None
    committed_receipt_sha256: str | None = None
    retention_route: str | None = None


@dataclass(frozen=True, slots=True)
class SourceIntakeItem:
    object_id: str
    generation: int
    remote_version: str
    observation_id: str
    work_id: str
    page_sequence: int
    item_sequence: int
    event_sha256: str


@dataclass(frozen=True, slots=True)
class SourceIntakeAdmission:
    tenant_id: str
    owner: str
    mapping_id: str
    mapping_revision: int
    connection_revision: int
    run_id: str
    destination: tuple[str, str, str]
    items: tuple[SourceIntakeItem, ...]


@dataclass(frozen=True, slots=True)
class SourcePublicationBinding:
    attempt_id: str
    descriptor_sha256: str
    source_revision: str | None = None
    processor_revision: str | None = None


class SourceExecutionAuthority(ABC):
    @abstractmethod
    async def permitted(self, admission: SourceIntakeAdmission, lease: BulkLease) -> bool:
        """Check current provider access to this exact supervisor-selected execution."""
        ...


class SourceIntakeGuard(ABC):
    @abstractmethod
    async def admit(self, admission: SourceIntakeAdmission) -> None: ...

    @abstractmethod
    async def bind(self, admission: SourceIntakeAdmission, ordinal: int, item_id: str) -> None: ...


class NativePublicationLocation(Protocol):
    async def require_shared_database(self) -> None:
        """Require that the current primary write and the native publication share a database."""
        ...


class NativePublicationLocations(Protocol):
    def locate(
        self,
        admission: SourceIntakeAdmission,
        receipt: NativeCommit,
        domains: object,
        structured_operations: Callable[[], object | None],
    ) -> NativePublicationLocation:
        """Bind the location check to the native resources used for this exact publication."""
        ...


class SourceAcknowledgementUnit(Protocol):
    async def acknowledge[T](
        self,
        admission: SourceIntakeAdmission,
        execution: object,
        receipt: NativeCommit,
        write_primary: Callable[[], Awaitable[T]],
    ) -> T:
        """Run the bounded write and return its result only after the owning transaction commits."""
        ...


class SourceIntakeWriter(ABC):
    """Private source producer boundary; proofs and write permits are never client input."""

    @property
    @abstractmethod
    def publication_locations(self) -> NativePublicationLocations: ...

    @abstractmethod
    def acknowledgement_for(self, location: NativePublicationLocation) -> SourceAcknowledgementUnit: ...

    @abstractmethod
    def is_run_execution(self, execution: object) -> bool: ...

    @abstractmethod
    async def admission_for(self, execution: BulkLease) -> SourceIntakeAdmission | None: ...

    @abstractmethod
    def prepare(
        self, admission: SourceIntakeAdmission, *, execution: object
    ) -> AbstractAsyncContextManager: ...

    @abstractmethod
    def fence(self, admission: SourceIntakeAdmission) -> AbstractAsyncContextManager: ...

    @abstractmethod
    def require_fence(self, admission: SourceIntakeAdmission) -> None: ...

    @abstractmethod
    async def validate_intake(self, admission: SourceIntakeAdmission, manifest) -> None: ...

    @abstractmethod
    async def pin_table_targets(
        self, admission: SourceIntakeAdmission, execution: BulkLease, identifiers: tuple[str, ...]
    ) -> None: ...

    @abstractmethod
    async def freeze_publication(
        self, admission: SourceIntakeAdmission, *, execution: BulkLease, members: tuple = ()
    ) -> SourcePublicationBinding: ...

    @abstractmethod
    def structured_producer(
        self, admission: SourceIntakeAdmission, *, execution, operation, publication
    ) -> AbstractAsyncContextManager: ...

    @abstractmethod
    def creation_operations(self, entries: tuple) -> tuple: ...

    @abstractmethod
    def open(self, admission: SourceIntakeAdmission, operations: tuple) -> AbstractAsyncContextManager: ...

    @abstractmethod
    async def publication_plan(
        self, admission: SourceIntakeAdmission, execution: BulkLease, receipt: NativeCommit
    ) -> tuple[tuple, tuple]: ...

    @abstractmethod
    async def replay_publication(self, admission, execution, receipt) -> bool: ...

    @abstractmethod
    def completion(
        self, admission: SourceIntakeAdmission, execution: BulkLease, receipt: NativeCommit
    ) -> AbstractAsyncContextManager: ...


class SourcePublicationFence(ABC):
    @abstractmethod
    async def check(self, lease: BulkLease) -> None: ...

    @abstractmethod
    async def reconcile(self, lease: BulkLease) -> None: ...

    @abstractmethod
    async def committed(self, lease: BulkLease, receipt: NativeCommit) -> None: ...

    @abstractmethod
    async def settle(self, lease: BulkLease, receipt: NativeCommit) -> None: ...


@dataclass(frozen=True)
class NativeTableCommit:
    catalog_table_id: str
    table_id: str
    snapshot_id: str
    n_columns: int
    n_rows_actual: int


@dataclass(frozen=True)
class NativeCommit:
    domain: Literal["canon", "structured"]
    native_workspace_id: str
    native_source_id: str
    native_asset_id: str
    sha256: str
    size_bytes: int
    source_version_id: str | None = None
    extraction_id: str | None = None
    n_chunks: int = 0
    object_key: str = field(default="", repr=False)
    file_version_id: str | None = None
    native_file_id: str | None = None
    tables: tuple[NativeTableCommit, ...] = ()
    source_attempt_id: str | None = None
    source_publication_sha256: str | None = None


@dataclass(frozen=True)
class NativeObservation:
    status: Literal["absent", "admitted", "failed", "prepared", "committed"]
    receipt: NativeCommit | None = None
    failure: NativeFailureProof | None = None


@runtime_checkable
class RetainedIntakePort(Protocol):
    async def recover_original(
        self, lease: BulkLease, scratch_file: Callable[[], AbstractContextManager[Path]]
    ) -> NativeCommit | None:
        """Process the exact retained original, or return None when no reservation has existed."""
        ...


class IntakeCapabilityUnavailable(Exception):
    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


class BulkIntakePort(ABC):
    @abstractmethod
    async def reserve(self, lease: BulkLease) -> None: ...
    @abstractmethod
    async def inspect(self, lease: BulkLease) -> NativeObservation: ...
    async def inspect_committed(self, lease: BulkLease) -> NativeObservation:
        raise IntakeCapabilityUnavailable(
            "Safe receipt inspection is unavailable", code="BULK_NATIVE_OUTCOME_UNRESOLVED"
        )

    @abstractmethod
    async def execute(self, lease: BulkLease, content: bytes) -> NativeCommit: ...
    async def execute_file(self, lease: BulkLease, path: Path) -> NativeCommit:
        raise IntakeCapabilityUnavailable(
            "This native intake does not support file transport", code="BULK_FILE_INTAKE_REQUIRED"
        )

    async def finalize_prepared(self, lease: BulkLease) -> NativeCommit:
        raise IntakeCapabilityUnavailable(
            "Prepared publication is unavailable", code="BULK_NATIVE_OUTCOME_UNRESOLVED"
        )

    @abstractmethod
    async def acknowledge(self, lease: BulkLease, receipt: NativeCommit) -> None: ...

    @abstractmethod
    async def acknowledge_committed(self, lease: BulkLease, receipt: NativeCommit) -> None: ...

    async def settle_source_receipt(self, lease: BulkLease, receipt: NativeCommit) -> None:
        raise IntakeCapabilityUnavailable(
            "Source receipt settlement is unavailable", code="SOURCE_PUBLICATION_DENIED"
        )
