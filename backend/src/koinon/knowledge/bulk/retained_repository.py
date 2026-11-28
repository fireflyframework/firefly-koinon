# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Append-only evidence for the source attempt that requested managed retention."""

from uuid import NAMESPACE_URL, uuid5

from koinon_storage.retention import OriginalIdentity, RetainedVersion
from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Base, Repository
from pyfly.kernel import ConflictException
from sqlalchemy import ForeignKey, String, select
from sqlalchemy.orm import Mapped, mapped_column

from koinon.integrations.content_sources.import_entities import SourceImportAttempt
from koinon.integrations.content_sources.lifecycle import _no_remote_unit
from koinon.knowledge.bulk.retained_originals import RetentionClaim, RetentionLedger, RetentionTarget


class SourceOriginalReservation(Base):
    __tablename__ = "koinon_content_original_reservations"
    attempt_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("koinon_content_imports.id"), primary_key=True
    )
    route: Mapped[str] = mapped_column(String(64))


class SourceOriginalVersion(Base):
    __tablename__ = "koinon_content_original_versions"
    attempt_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("koinon_content_original_reservations.attempt_id"), primary_key=True
    )
    endpoint: Mapped[str] = mapped_column(String(2048))
    namespace: Mapped[str] = mapped_column(String(255))
    key: Mapped[str] = mapped_column(String(2048))
    version_id: Mapped[str] = mapped_column(String(1024))


def _changed():
    return ConflictException("Retained source original identity differs", code="SOURCE_RETENTION_CHANGED")


@repository(name="knowledge.bulk.retention_ledger")
class SourceOriginalRepository(Repository[SourceOriginalReservation, str], RetentionLedger):
    def require_detached(self) -> None:
        _no_remote_unit()

    async def claim(self, target: RetentionTarget, route: str, *, reserve: bool) -> RetentionClaim:
        session = self._require_session()
        operation = (
            SourceImportAttempt.content_operation_id
            if target.replacement
            else SourceImportAttempt.intake_item_id
        )
        attempt = (
            await session.execute(
                select(SourceImportAttempt.id)
                .where(
                    SourceImportAttempt.tenant_id == target.tenant_id,
                    operation == target.operation_id,
                    SourceImportAttempt.source_id == target.source_id,
                    SourceImportAttempt.asset_id == target.asset_id,
                    SourceImportAttempt.sha256 == target.sha256,
                    SourceImportAttempt.size_bytes == target.size_bytes,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if attempt is None:
            raise _changed()
        reservation = await session.get(SourceOriginalReservation, attempt)
        state = "existing"
        if reservation is None:
            state = "unreserved"
            if reserve:
                session.add(SourceOriginalReservation(attempt_id=attempt, route=route))
                await session.flush()
                state = "created"
        elif reservation.route != route:
            raise _changed()
        # The source attempt is a durable hash of tenant, object and generation.
        operation_id = uuid5(NAMESPACE_URL, f"urn:koinon:retained-original:{attempt}")
        original = OriginalIdentity(operation_id, f"sources/{attempt}", target.size_bytes, target.sha256)
        row = await session.get(SourceOriginalVersion, attempt)
        reference = None
        if row is not None:
            reference = RetainedVersion(original, row.endpoint, row.namespace, row.key, row.version_id)
        return RetentionClaim(attempt, original, state, reference)

    async def bind(self, target: RetentionTarget, route: str, reference: RetainedVersion) -> None:
        claim = await self.claim(target, route, reserve=False)
        if claim.state != "existing" or reference.original != claim.original:
            raise _changed()
        if claim.reference is not None:
            if reference != claim.reference:
                raise _changed()
            return
        self._require_session().add(
            SourceOriginalVersion(
                attempt_id=claim.attempt_id,
                endpoint=reference.endpoint,
                namespace=reference.namespace,
                key=reference.key,
                version_id=reference.version_id,
            )
        )
        await self._require_session().flush()
