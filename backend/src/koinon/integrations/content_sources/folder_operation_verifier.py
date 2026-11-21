# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Verify leased folder contents and acknowledge only a committed per-file receipt."""

import asyncio
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from pyfly.kernel import ConflictException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from koinon.integrations.content_sources.adoption_postgres import FolderVerifierRecords
from koinon.integrations.content_sources.adoption_verification import (
    ObservedProviderFile,
    _PublicationVerification,
)
from koinon.integrations.content_sources.adoption_work import OperationVerificationWork
from koinon.integrations.content_sources.file_intake_port import changed
from koinon.integrations.content_sources.folder_policy_upgrades import VerificationResult
from koinon.integrations.content_sources.provider_observation import (
    ObservationUnavailable,
    OperationObservationFailure,
)


@dataclass(frozen=True, slots=True)
class OperationObservation(ObservedProviderFile):
    observed_at: datetime


class OperationProvider:
    def __init__(self, observer):
        self.observer = observer

    async def observe(self, work: OperationVerificationWork) -> OperationObservation:
        # Start the freshness window before the authenticated observer contacts the provider.
        started = datetime.now(UTC)
        remote = await self.observer.observe(work)
        return OperationObservation(**asdict(remote), observed_at=started)


class FolderOperationRecords:
    def __init__(self, records: FolderVerifierRecords):
        self.records = records

    def _primary(self):
        return self.records._connection(self.records.primary, self.records.primary_role)

    async def candidate(self, work: OperationVerificationWork):
        async with self._primary() as conn:
            value = await conn.scalar(
                text(
                    """SELECT koinon_adoption.operation_candidate(
                        CAST(:operation_id AS uuid),:object_id,:lease)"""
                ),
                asdict(work),
            )
            if not isinstance(value, dict) or value.get("action") != "settle":
                raise changed()
            return value

    async def workbook(self, work: OperationVerificationWork):
        async with self._primary() as conn:
            value = await conn.scalar(
                text(
                    """SELECT koinon_adoption.operation_workbook(
                        CAST(:operation_id AS uuid),:object_id,:lease)"""
                ),
                asdict(work),
            )
            if not isinstance(value, dict):
                raise changed()
            return value

    async def document(self, candidate):
        return await self.records.document(candidate)

    async def finish(self, work, candidate, stamp, complete, remote: OperationObservation):
        async with self._primary() as conn:
            result = await conn.scalar(
                text("""SELECT koinon_adoption.finish_operation_item(
                    CAST(:operation_id AS uuid),:object_id,:lease,
                    CAST(:candidate AS jsonb),CAST(:stamp AS jsonb),
                    :completion,:digest,:remote_digest,:remote_size,:observed)"""),
                {
                    **asdict(work),
                    "candidate": json.dumps(candidate),
                    "stamp": json.dumps(stamp),
                    "completion": complete.identity,
                    "digest": complete.sha256,
                    "remote_digest": remote.sha256,
                    "remote_size": remote.size,
                    "observed": remote.observed_at,
                },
            )
            if (
                not isinstance(result, dict)
                or result.get("operation_id") != work.operation_id
                or (result.get("state") not in {"verifying", "ready"})
            ):
                raise changed()
        return "settled"


class FolderOperationVerification(_PublicationVerification[OperationVerificationWork]):
    def __init__(self, records, retention, observer):
        super().__init__(records, retention, OperationProvider(observer))

    async def verify(self, work: OperationVerificationWork) -> VerificationResult:
        try:
            # Return before the worker's 115-second transport deadline and the two-minute lease.
            async with asyncio.timeout(110):
                return "verified" if await self._verify(work) == "settled" else "unavailable"
        except OperationObservationFailure as error:
            return error.result
        except ConflictException:
            return "changed"
        except ObservationUnavailable:
            return "unavailable"
        except DBAPIError as error:
            state = getattr(error.orig, "sqlstate", "") or ""
            if state == "23514":
                return "changed"
            if state.startswith(("08", "40", "53")) or state in {"55P03", "57014"}:
                return "retryable"
            return "unavailable"
        except (TimeoutError, OSError):
            return "retryable"
