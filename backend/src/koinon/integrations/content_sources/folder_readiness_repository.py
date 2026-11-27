# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL observations from the configured worker and its durable retention probe."""

import asyncio
import json
from dataclasses import asdict, dataclass
from uuid import UUID

from koinon_storage.retention import OriginalIdentity, RetainedVersion
from pyfly.container import repository
from pyfly.core import Config
from pyfly.data.transaction import current_unit_of_work
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from koinon.catalog.entities import Tenant
from koinon.integrations.content_sources.folder_execution_readiness import (
    FolderExecutionRequirements,
    FolderExecutionStatus,
)
from koinon.integrations.content_sources.folder_processing_prerequisites import workspace_processing_status
from koinon.integrations.content_sources.read_repository import SourceReadRepository
from koinon.security.authority import primary_authority


@dataclass(frozen=True, slots=True)
class ProbeReservation:
    operation_id: UUID
    create: bool
    reference: RetainedVersion | None


async def reserve_probe(session, route: str) -> ProbeReservation:
    operation = await session.scalar(
        text("""INSERT INTO public.koinon_folder_retention_probes(route_sha256) VALUES(:route)
                ON CONFLICT(route_sha256) DO NOTHING RETURNING operation_id"""),
        {"route": route},
    )
    if operation is not None:
        return ProbeReservation(operation, True, None)
    operation, value = (
        await session.execute(
            text(
                "SELECT operation_id,reference FROM public.koinon_folder_retention_probes "
                "WHERE route_sha256=:route"
            ),
            {"route": route},
        )
    ).one()
    reference = None
    if value is not None:
        original = OriginalIdentity(
            **{**value["original"], "operation_id": UUID(value["original"]["operation_id"])}
        )
        if original.operation_id != operation:
            raise ValueError("Retained probe operation does not match its reservation")
        reference = RetainedVersion(**{**value, "original": original})
    return ProbeReservation(operation, False, reference)


async def bind_probe(session, route: str, operation: UUID, reference: RetainedVersion, *, created_now: bool):
    if reference.original.operation_id != operation:
        raise ValueError("Retained probe operation does not match its reservation")
    value = asdict(reference)
    value["original"]["operation_id"] = str(operation)
    updated = await session.scalar(
        text("""UPDATE public.koinon_folder_retention_probes
                SET reference=CAST(:reference AS jsonb),
                    created_at=CASE WHEN :created THEN clock_timestamp() ELSE created_at END
                WHERE route_sha256=:route AND operation_id=:operation RETURNING verified_at"""),
        {"route": route, "operation": operation, "created": created_now, "reference": json.dumps(value)},
    )
    if updated is None:
        raise ValueError("Retained probe reservation changed")


async def record_observation(
    session,
    instance,
    *,
    reason=None,
    route=None,
    routing=None,
    processors=None,
    epochs=None,
    logins=None,
    worker_projection=None,
):
    await session.execute(
        text("""
        INSERT INTO public.koinon_folder_worker_readiness(
            instance_id,reason,route_sha256,routing_revision,processors,native_epochs,native_logins,worker_projection)
        VALUES(:instance,:reason,:route,:routing,CAST(:processors AS jsonb),
               CAST(:epochs AS jsonb),CAST(:logins AS jsonb),CAST(:projection AS jsonb))
        ON CONFLICT(instance_id) DO UPDATE SET reason=EXCLUDED.reason,route_sha256=EXCLUDED.route_sha256,
            routing_revision=EXCLUDED.routing_revision,processors=EXCLUDED.processors,
            native_epochs=EXCLUDED.native_epochs,native_logins=EXCLUDED.native_logins,
            worker_projection=EXCLUDED.worker_projection
    """),
        {
            "instance": instance,
            "reason": reason,
            "route": route,
            "routing": routing,
            "processors": json.dumps(processors or {}),
            "epochs": json.dumps(epochs or {}),
            "logins": json.dumps(logins or {}),
            "projection": json.dumps(worker_projection) if worker_projection is not None else None,
        },
    )
    await session.execute(
        text("""
        DELETE FROM public.koinon_folder_worker_readiness WHERE instance_id IN (
            SELECT instance_id FROM public.koinon_folder_worker_readiness WHERE expires_at < clock_timestamp()
            ORDER BY expires_at LIMIT 100 FOR UPDATE SKIP LOCKED)
    """)
    )


def unavailable(reason):
    return FolderExecutionStatus(False, reason, None)


async def latest_status(session, requirements, login, observation_id=None):
    try:
        identifier = UUID(observation_id) if observation_id is not None else None
    except (ValueError, AttributeError):
        return None, unavailable("worker_unavailable")
    modes = list(requirements.modes)
    processors = dict(requirements.processor_revisions)
    if not modes or not set(modes) <= {"document", "dataset"} or not set(modes) <= processors.keys():
        return None, unavailable("processing_changed")
    required = {mode: processors[mode] for mode in modes}
    # The static native status function holds its policy-table read locks through the caller's transaction.
    epoch = await session.scalar(text("SELECT public.koinon_folder_publication_epochs()"))
    current_epochs = epoch if isinstance(epoch, dict) else {}
    params = {
        "login": login,
        "identifier": identifier,
        "modes": modes,
        "routing": requirements.routing_revision,
        "processors": json.dumps(required),
        "epochs": json.dumps({mode: current_epochs[mode] for mode in modes if mode in current_epochs}),
        "tenant": requirements.tenant_id,
        "workspace": requirements.workspace_id,
        "active": all(mode in current_epochs for mode in modes),
    }
    candidate = (
        await session.execute(
            text("""
        SELECT instance_id,observation_id,coalesce(reason,
            CASE WHEN routing_revision IS DISTINCT FROM :routing
                  OR NOT processors @> CAST(:processors AS jsonb)
                THEN 'processing_changed'
            WHEN NOT CAST(:active AS boolean) OR NOT native_epochs @> CAST(:epochs AS jsonb)
                  OR NOT native_logins ?& CAST(:modes AS text[])
                THEN 'native_publication_unavailable'
            WHEN CAST(:workspace AS text) IS NOT NULL AND 'document'=ANY(CAST(:modes AS text[])) THEN
                CASE WHEN public.koinon_folder_projection_matches(:tenant,:workspace,worker_projection)
                     IS NOT TRUE THEN 'native_publication_unavailable' END
            END) AS failure
        FROM public.koinon_folder_worker_readiness
        WHERE worker_login=:login
          AND database_oid=(SELECT oid FROM pg_database WHERE datname=current_database())
          AND expires_at>clock_timestamp() AND protocol=1
          AND (CAST(:identifier AS uuid) IS NULL OR observation_id=:identifier)
        ORDER BY failure NULLS FIRST, observed_at DESC LIMIT 1
    """),
            params,
        )
    ).first()
    if candidate is None:
        return None, unavailable("worker_unavailable")
    if candidate.failure:
        return None, unavailable(candidate.failure)
    return candidate.instance_id, FolderExecutionStatus(True, None, str(candidate.observation_id))


async def hold_worker_lock(session, instance: UUID) -> bool:
    params = {"instance": str(instance)}
    # A new statement snapshot must see any invalidation committed by a concurrent heartbeat.
    locked = await session.scalar(
        text("""
            SELECT CASE WHEN current_setting('transaction_isolation') IN ('read committed','read uncommitted')
                THEN pg_try_advisory_xact_lock_shared(hashtextextended(:instance,7521)) END
        """),
        params,
    )
    if locked is not False:
        return locked is True

    # On overlap, let a short heartbeat commit. Preserve the caller's timeout and transaction on failure.
    try:
        async with session.begin_nested():
            previous, milliseconds = (
                await session.execute(
                    text(
                        "SELECT current_setting('lock_timeout'), setting::integer "
                        "FROM pg_catalog.pg_settings WHERE name='lock_timeout'"
                    )
                )
            ).one()
            cap_wait = milliseconds == 0 or milliseconds > 500
            if cap_wait:
                await session.execute(text("SELECT set_config('lock_timeout','500ms',true)"))
            await session.execute(
                text("SELECT pg_advisory_xact_lock_shared(hashtextextended(:instance,7521))"), params
            )
            if cap_wait:
                await session.execute(
                    text("SELECT set_config('lock_timeout',:previous,true)"), {"previous": previous}
                )
        return True
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) == "55P03":
            return False
        raise


@repository(name="content_sources.folder_readiness")
class SqlFolderExecutionReadiness:
    def __init__(self, records: SourceReadRepository, config: Config):
        self.records = records
        self.login = config.get("koinon.answers.release_proofs.publisher_role", "koinon_answer_publisher")

    async def inspect(self, requirements: FolderExecutionRequirements) -> FolderExecutionStatus:
        try:
            async with primary_authority():
                session = self.records._require_session()
                _, status = await latest_status(session, requirements, self.login)
                return await workspace_processing_status(session, requirements, status, lock=False)
        except DBAPIError:
            return unavailable("installation_unavailable")

    async def hold(
        self, requirements: FolderExecutionRequirements, observation_id: str | None
    ) -> FolderExecutionStatus:
        unit = current_unit_of_work("primary")
        if (
            unit is None
            or unit.completed
            or unit.read_only
            or observation_id is None
            or unit.owner_task is not asyncio.current_task()
        ):
            return unavailable("installation_unavailable")
        try:
            session = self.records._require_session()
            if unit.resource is not session:
                return unavailable("installation_unavailable")
            if requirements.workspace_id is not None:
                # Assignment writers lock the tenant before touching the workspace.
                # Match that order before the native readiness query locks the catalog row.
                await session.scalar(
                    select(Tenant.id).where(Tenant.id == requirements.tenant_id).with_for_update(read=True)
                )
            instance, status = await latest_status(session, requirements, self.login, observation_id)
            if instance is None:
                return status
            if not await hold_worker_lock(session, instance):
                return unavailable("worker_unavailable")
            _, current = await latest_status(session, requirements, self.login, status.observation_id)
            return await workspace_processing_status(session, requirements, current, lock=True)
        except DBAPIError:
            return unavailable("installation_unavailable")
