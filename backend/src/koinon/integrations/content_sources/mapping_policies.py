# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Immutable human reviews and accepted authority have independent revisions."""

import asyncio
import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial, wraps
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from pydantic import BaseModel
from pyfly.container import repository, service
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from koinon.integrations.content_sources.dtos import Account, SourceScope
from koinon.integrations.content_sources.entities import PersonalSourceConnection
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.folder_execution_gate import (
    FolderExecutionHold,
    prepare_folder_execution,
)
from koinon.integrations.content_sources.folder_execution_readiness import FolderExecutionReadiness
from koinon.integrations.content_sources.lifecycle import _no_remote_unit
from koinon.integrations.content_sources.mapping_ancestry import FolderAncestry
from koinon.integrations.content_sources.mapping_dtos import MappingReviewInput
from koinon.integrations.content_sources.mapping_entities import SourceMapping, SourceObject
from koinon.integrations.content_sources.mapping_preview import SourceMappingPreview
from koinon.integrations.content_sources.mapping_review import SourceMappingReviews
from koinon.integrations.content_sources.mapping_v2_dtos import (
    FolderMappingReviewInput,
    FolderPolicyOperationOutput,
    current_folder_processing,
    normalize_mapping_policy,
    parse_mapping_policy,
    require_mapping_processing,
)
from koinon.integrations.content_sources.mapping_validation import (
    GuardedManifest,
    SealedValidation,
    SourceMappingValidations,
    effective_selection,
)
from koinon.integrations.content_sources.mapping_validation import (
    digest as validation_digest,
)
from koinon.integrations.content_sources.mapping_validation_entities import SourceMappingValidationEntry
from koinon.integrations.content_sources.paused_policy_verification import (
    DurablePolicyProof,
    PausedPolicyOperation,
    PausedPolicyVerifier,
)
from koinon.integrations.content_sources.read_authority import source_authority
from koinon.integrations.content_sources.reader_access import _OperationToken
from koinon.integrations.content_sources.sessions import SourceBrowserSessions
from koinon.integrations.content_sources.settings import ContentSourceSettings
from koinon.integrations.content_sources.sync_controls import ACTIVE_RUNS, _conflict
from koinon.integrations.content_sources.sync_dtos import (
    SourceDestinationPresentation,
    SourceDestinationSegment,
    SourceExcludedItem,
    SourceExcludedItemPage,
    SourcePolicyApplyInput,
    SourcePolicyOperationOutput,
    SourcePolicyReviewInput,
    SourceReviewPage,
    SourceReviewRootPresentation,
)
from koinon.integrations.content_sources.sync_entities import (
    SourceMappingPolicy,
    SourcePolicyOperation,
    SourceSyncRun,
    SourceSyncState,
)
from koinon.integrations.content_sources.sync_schedule import next_occurrence
from koinon.jobs.errors import JobConflict
from koinon.security.authority import primary_authority


def policy_digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def family_digest(value, api_version, upgrade_id=None):
    if upgrade_id is not None:
        value = ["folder-upgrade-operation", str(upgrade_id), value]
    return policy_digest(value if api_version == 1 else ["content-sources-api-v2", value])


def policy_deadline(method):
    """One deadline includes admission, provider work and the final transaction."""

    @wraps(method)
    async def bounded(*args, **kwargs):
        try:
            async with asyncio.timeout(120):
                return await method(*args, **kwargs)
        except TimeoutError:
            raise SourceError("timeout") from None

    return bounded


def review_payload(request):
    """An omitted optional validation preserves historical command receipt identity."""
    return request.model_dump(
        mode="json", exclude={"validation_id"} if request.validation_id is None else set()
    )


def validation_reference(sealed, mapping_id, expected_revision):
    if sealed is None:
        return None
    return {
        "id": str(sealed.validation_id),
        "revision": sealed.revision,
        "manifest_sha256": sealed.manifest_sha256,
        "mapping_id": mapping_id,
        "expected_revision": expected_revision,
    }


def sealed_root(sealed, root_id):
    proof = json.loads(sealed.root_proof_json)
    root = proof["root"]
    paths = dict(proof["ancestry"]["paths"])
    if root["item_id"] != root_id or root["kind"] not in {"file", "folder"}:
        raise _conflict("SOURCE_VALIDATION_CHANGED")
    if root["kind"] == "file":
        if len(root["parents"]) != 1:
            raise _conflict("SOURCE_VALIDATION_CHANGED")
        parent = root["parents"][0]
        return "file", (root_id, parent, *paths[parent])
    return "folder", (root_id, *paths[root_id])


@dataclass(frozen=True, slots=True)
class PolicyCapture:
    connection_revision: int
    authority: dict
    authority_sha256: str
    root_ancestry: tuple[str, ...]
    preview_sha256: str
    preview_complete: bool
    preview_collisions: int
    captured_at: datetime
    expires_at: datetime
    root_kind: str = "folder"
    validation: SealedValidation | None = None
    validation_mapping_revision: int | None = None
    processing_revision: str | None = None


@repository(name="content_sources.policies")
class SourcePolicyRepository(Repository[SourceMappingPolicy, str]):
    """Caller retains canonical tenant/destination locks; remote proof precedes entry."""

    async def legacy_inputs_need_review(self, tenant, owner, mapping_id, *, limit, routes, excluded):
        """Check retained history, including excluded and no-longer-visible files."""
        session = self._require_session()
        return await session.scalar(
            text("""
                WITH retained AS MATERIALIZED (
                    SELECT o.id, o.item_id, o.remote_kind, o.remote_name, o.published_local_revision,
                           o.remote_ancestry_json
                    FROM koinon_content_objects o
                    JOIN koinon_content_mappings m ON (m.tenant_id,m.id)=(o.tenant_id,o.mapping_id)
                    WHERE (m.tenant_id,m.owner,m.id,m.schema_version)=(:tenant,:owner,:mapping,1)
                      AND ((o.remote_kind IS DISTINCT FROM 'folder' AND
                            (o.published_native_version_id IS NOT NULL
                             OR o.published_local_revision IS NOT NULL))
                        OR EXISTS (SELECT 1 FROM koinon_content_imports a
                            JOIN koinon_content_imported_versions v
                              ON (v.tenant_id,v.attempt_id)=(a.tenant_id,a.id)
                            WHERE (a.tenant_id,a.mapping_id,a.object_id)=(o.tenant_id,o.mapping_id,o.id)))
                    ORDER BY o.id LIMIT (:bound + 1)
                )
                SELECT (SELECT count(*) FROM retained) > :bound OR EXISTS (
                    SELECT 1 FROM retained o CROSS JOIN LATERAL public.koinon_adoption_producer(
                        :tenant,:mapping,o.id,o.published_local_revision) AS source(proof)
                    WHERE o.remote_kind IS DISTINCT FROM 'file' OR proof->>'processor_revision' IS NULL
                       OR proof->>'retained_version_id' IS NULL
                       OR proof->'same_source_and_destination' IS DISTINCT FROM 'true'::jsonb
                       OR proof->>'format_observation' IS NULL OR o.item_id=ANY(CAST(:excluded AS text[]))
                       OR CAST(o.remote_ancestry_json AS jsonb) ?| CAST(:excluded AS text[])
                       OR proof#>>'{format_observation,mime_type}' LIKE 'application/vnd.google-apps.%'
                       OR NOT EXISTS (
                           SELECT 1 FROM jsonb_array_elements(CAST(:routes AS jsonb)) route
                           WHERE right(lower(proof#>>'{format_observation,name}'),length(route->>'format'))
                                     =route->>'format'
                             AND right(lower(o.remote_name),length(route->>'format'))=route->>'format'
                             AND proof->>'processor_revision'=route->>'processor_revision'
                             AND (proof->>'native_domain',route->>'mode') IN
                                 (('canon','document'),('structured','dataset'))))
            """),
            {
                "tenant": tenant,
                "owner": owner,
                "mapping": mapping_id,
                "bound": limit,
                "routes": json.dumps(routes),
                "excluded": list(excluded),
            },
        )

    async def require_current_upgrade(self, policy):
        reviewed = policy.policy_json.get("adoption_review")
        if reviewed is None or policy.accepted_at is not None:
            return
        baseline = reviewed["baseline"]
        state = await self._require_session().scalar(
            select(SourceSyncState.mapping_id).where(
                SourceSyncState.tenant_id == policy.tenant_id,
                SourceSyncState.mapping_id == policy.mapping_id,
                SourceSyncState.revision == baseline["state_revision"],
                SourceSyncState.accepted_policy_id == baseline["policy_id"],
                SourceSyncState.enabled.is_(False),
            )
        )
        if state is None:
            raise JobConflict(
                "The folder synchronization changed. Review it again.", code="SOURCE_REVIEW_CHANGED"
            )

    async def _upgrade_check(self, statement, **parameters):
        try:
            return await self._require_session().scalar(statement, parameters)
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) in {"23514", "42501", "42883", "3F000"}:
                raise JobConflict(
                    "The retained files could not be verified against this folder policy.",
                    code="SOURCE_PUBLICATION_REVIEW_REQUIRED",
                ) from error
            raise

    async def begin_paused(self, operation: PausedPolicyOperation, bound: int):
        return await self._upgrade_check(
            text(
                "SELECT koinon_adoption.begin_paused(:tenant,:owner,:mapping,:validation,"
                ":operation,:purpose,:session_hash,CAST(:request AS jsonb),:bound)"
            ),
            **operation.parameters(),
            bound=bound,
        )

    async def guarded_manifest(self, operation_id, tenant, owner, mapping, validation, browser, selection):
        # A witness applies only within the primary transaction that read it.
        result = await self._upgrade_check(
            text(
                "SELECT koinon_adoption.consume_operation(:id,:tenant,:owner,:mapping,:validation,"
                ":browser,CAST(:selection AS jsonb),'check_seal')"
            ),
            id=operation_id,
            tenant=tenant,
            owner=owner,
            mapping=mapping,
            validation=validation,
            browser=browser,
            selection=selection,
        )
        if result == {"guarded": False, "manifest_sha256": None}:
            return None
        if isinstance(result, dict) and result.get("guarded") is True:
            manifest = result.get("manifest_sha256")
            if isinstance(manifest, str) and len(manifest) == 64:
                return manifest
        raise _conflict("SOURCE_VALIDATION_CHANGED")

    async def consume_upgrade_proof(self, proof):
        if isinstance(proof, DurablePolicyProof):
            await self._upgrade_check(
                text("SELECT koinon_adoption.consume_operation(:id,:tenant,:owner,:mapping,:validation,"
                     ":session_hash,CAST(:request AS jsonb),:purpose)"),
                id=proof.operation_id, **proof.scope.parameters(),
            )
        else:
            await self.consume_paused(*proof)

    async def consume_paused(self, challenge_id: UUID, operation: PausedPolicyOperation):
        await self._upgrade_check(
            text("SELECT koinon_adoption.consume_paused(:challenge,:tenant,:owner,:mapping,:validation,"
                 ":operation,:purpose,:session_hash,CAST(:request AS jsonb))"),
            challenge=challenge_id, **operation.parameters(),
        )

    async def receipt(self, tenant, owner, operation, action, digest):
        row = await self._require_session().scalar(
            select(SourcePolicyOperation).where(
                SourcePolicyOperation.tenant_id == tenant,
                SourcePolicyOperation.owner == owner,
                SourcePolicyOperation.operation_id == operation,
            )
        )
        if row is None:
            return None
        if row.action != action or not hmac.compare_digest(row.payload_sha256, digest):
            raise _conflict("IDEMPOTENCY_CONFLICT")
        result_type = (
            FolderPolicyOperationOutput
            if getattr(row, "api_version", 1) == 2
            else SourcePolicyOperationOutput
        )
        return result_type.model_validate(row.result_json)

    async def _connection(self, tenant, owner, identifier):
        row = await self._require_session().scalar(
            select(PersonalSourceConnection)
            .where(
                PersonalSourceConnection.id == identifier,
                PersonalSourceConnection.tenant_id == tenant,
                PersonalSourceConnection.owner == owner,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise _conflict("SOURCE_UNAVAILABLE")
        return row

    async def _mapping(self, tenant, owner, identifier):
        row = await self._require_session().scalar(
            select(SourceMapping)
            .where(
                SourceMapping.id == identifier,
                SourceMapping.tenant_id == tenant,
                SourceMapping.owner == owner,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise _conflict("SOURCE_UNAVAILABLE")
        return row

    @staticmethod
    def _fresh(connection, capture):
        if (
            connection.status != "connected"
            or connection.secret_ciphertext is None
            or connection.refresh_operation is not None
            or connection.revision != capture.connection_revision
            or source_authority(connection) != (capture.authority, capture.authority_sha256)
        ):
            raise _conflict("SOURCE_AUTHORITY_CHANGED")

    async def latest(self, tenant, mapping_id):
        return await self._require_session().scalar(
            select(func.max(SourceMappingPolicy.revision)).where(
                SourceMappingPolicy.tenant_id == tenant,
                SourceMappingPolicy.mapping_id == mapping_id,
            )
        )

    async def _baseline(self, tenant, mapping):
        state = await self._require_session().scalar(
            select(SourceSyncState)
            .where(
                SourceSyncState.tenant_id == tenant,
                SourceSyncState.mapping_id == mapping.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if state is None:
            return {"policy_id": None, "revision": None}, None
        accepted = await self._require_session().get(SourceMappingPolicy, state.accepted_policy_id)
        if accepted is None or accepted.accepted_at is None or accepted.revision != mapping.revision:
            raise _conflict()
        return {"policy_id": accepted.id, "revision": accepted.revision}, state

    async def _record(self, tenant, owner, operation, action, policy, expected, digest, *, api_version=1):
        receipt_id = str(uuid4())
        result_type = FolderPolicyOperationOutput if api_version == 2 else SourcePolicyOperationOutput
        result = result_type(
            receipt_id=receipt_id,
            operation_id=operation,
            action=action,
            mapping_id=policy.mapping_id,
            policy_id=policy.id,
            expected_policy_revision=expected,
            result_policy_revision=policy.revision,
            review_digest=policy.review_digest,
            review_expires_at=policy.review_expires_at,
            disposition="reviewed" if action == "review" else "accepted",
        )
        self._require_session().add(
            SourcePolicyOperation(
                **({"api_version": 2} if api_version == 2 else {}),
                id=receipt_id,
                tenant_id=tenant,
                owner=owner,
                operation_id=operation,
                action=action,
                mapping_id=policy.mapping_id,
                policy_id=policy.id,
                expected_policy_revision=expected,
                result_policy_revision=policy.revision,
                payload_sha256=digest,
                result_json=result.model_dump(mode="json", by_alias=True),
            )
        )
        await self._require_session().flush()
        return result

    async def review(
        self,
        tenant: str,
        owner: str,
        request: SourcePolicyReviewInput,
        session_hash: str,
        capture: PolicyCapture,
        *,
        mapping_id=None,
        expected_revision=None,
        selected=None,
        api_version=1,
        upgrade_limit: int | None = None,
        paused_proof: DurablePolicyProof | tuple[UUID, PausedPolicyOperation] | None = None,
    ):
        session = self._require_session()
        connection = await self._connection(tenant, owner, request.connection_id)
        mapping = await self._mapping(tenant, owner, mapping_id) if mapping_id else None
        upgrade_id = paused_proof.operation_id if isinstance(paused_proof, DurablePolicyProof) else None
        digest = family_digest(
            ["review", mapping_id, expected_revision, review_payload(request)], api_version, upgrade_id
        )
        previous = await self.receipt(tenant, owner, request.operation_id, "review", digest)
        if previous is not None:
            return previous
        self._fresh(connection, capture)
        if capture.expires_at <= datetime.now(UTC) or len(session_hash) != 64:
            raise _conflict("SOURCE_REVIEW_EXPIRED")
        if request.validation_id is not None and (
            capture.validation is None
            or capture.validation.validation_id != request.validation_id
            or capture.validation.manifest_sha256 != capture.preview_sha256
            or not capture.preview_complete
            or capture.preview_collisions
        ):
            raise _conflict("SOURCE_VALIDATION_CHANGED")
        latest = await self.latest(tenant, mapping.id) if mapping else None
        if latest != expected_revision or (mapping and mapping.status == "retired"):
            raise _conflict("SOURCE_POLICY_CONFLICT")
        if mapping and (mapping.connection_id, mapping.drive_id, mapping.root_id) != (
            request.connection_id,
            request.drive_id,
            request.root_id,
        ):
            raise _conflict("SOURCE_POLICY_CONFLICT")
        policy_request = selected or MappingReviewInput.model_validate(
            request.model_dump(exclude={"operation_id", "expected_revision", "validation_id"})
        )
        policy_request = effective_selection(policy_request, capture.root_kind)
        payload = policy_request.model_dump(mode="json")
        schema_version = getattr(policy_request, "schema_version", 1)
        adoption_review = None
        if mapping is not None and mapping.schema_version != schema_version:
            if (mapping.schema_version, schema_version, api_version) != (1, 2, 2) or upgrade_limit is None:
                raise _conflict("SOURCE_POLICY_UPGRADE_REQUIRED")
            if paused_proof is not None:
                await self.consume_upgrade_proof(paused_proof)
            adoption_review = await self._upgrade_check(
                text(
                    "SELECT koinon_adoption.population("
                    ":tenant, :owner, :mapping, CAST(:request AS jsonb), :bound)"
                ),
                tenant=tenant,
                owner=owner,
                mapping=mapping.id,
                request=json.dumps(payload),
                bound=upgrade_limit,
            )
        if mapping is None:
            identifier = str(uuid5(NAMESPACE_URL, json.dumps([tenant, owner, request.operation_id])))
            mapping = SourceMapping(
                id=identifier,
                schema_version=schema_version,
                tenant_id=tenant,
                owner=owner,
                connection_id=connection.id,
                provider=connection.provider,
                external_subject=connection.external_subject,
                external_tenant=connection.external_tenant,
                issuer=connection.issuer,
                config_fingerprint=connection.config_fingerprint,
                drive_id=request.drive_id,
                root_id=request.root_id,
                workspace_id=request.destination.workspace_id,
                project_id=request.destination.project_id,
                parent_id=request.destination.parent_id,
                request_json=payload,
                request_sha256=policy_digest(payload),
                status="reviewed",
                revision=1,
                reviewed_at=capture.captured_at,
                reviewed_expires_at=capture.expires_at,
            )
            session.add(mapping)
            await session.flush()
        baseline, _ = await self._baseline(tenant, mapping)
        revision = (latest or 0) + 1
        if revision > 2147483646:
            raise _conflict("SOURCE_POLICY_CONFLICT")
        immutable = {
            "request": payload,
            "authority": capture.authority,
            "accepted_baseline": baseline,
            "prepared_session_hash": session_hash,
            "processing_revision": capture.processing_revision,
            "preview_sha256": capture.preview_sha256,
            "preview_complete": capture.preview_complete,
            "preview_collisions": capture.preview_collisions,
            "root_kind": capture.root_kind,
            "validation": validation_reference(
                capture.validation, mapping_id, capture.validation_mapping_revision
            ),
        }
        if isinstance(paused_proof, DurablePolicyProof):
            immutable["upgrade_operation_id"] = str(paused_proof.operation_id)
        if adoption_review is not None:
            immutable["adoption_review"] = adoption_review
        if api_version == 2:
            immutable["api_version"] = 2
        identifier = str(uuid4())
        sha256 = policy_digest(immutable)
        policy = SourceMappingPolicy(
            id=identifier,
            schema_version=schema_version,
            **({"api_version": 2} if api_version == 2 else {}),
            tenant_id=tenant,
            owner=owner,
            mapping_id=mapping.id,
            revision=revision,
            mapping_revision=revision,
            authority_sha256=capture.authority_sha256,
            policy_json=immutable,
            policy_sha256=sha256,
            root_ancestry_json=list(capture.root_ancestry),
            review_id=identifier,
            review_digest=policy_digest([mapping.id, identifier, revision, sha256]),
            review_expires_at=capture.expires_at,
        )
        session.add(policy)
        await session.flush()
        return await self._record(
            tenant, owner, request.operation_id, "review", policy, latest, digest, api_version=api_version
        )

    async def apply(
        self,
        tenant: str,
        owner: str,
        mapping_id: str,
        request: SourcePolicyApplyInput,
        session_hash: str,
        capture: PolicyCapture,
        *,
        at=None,
        api_version=1,
        hold_folder_execution: FolderExecutionHold | None = None,
        upgrade_limit: int | None = None,
        paused_proof: DurablePolicyProof | tuple[UUID, PausedPolicyOperation] | None = None,
    ):
        session = self._require_session()
        identity = await session.scalar(
            select(SourceMapping.connection_id).where(
                SourceMapping.id == mapping_id,
                SourceMapping.tenant_id == tenant,
                SourceMapping.owner == owner,
            )
        )
        if identity is None:
            raise _conflict("SOURCE_UNAVAILABLE")
        connection = await self._connection(tenant, owner, identity)
        mapping = await self._mapping(tenant, owner, mapping_id)
        upgrade_id = paused_proof.operation_id if isinstance(paused_proof, DurablePolicyProof) else None
        digest = family_digest(
            ["apply", mapping_id, request.model_dump(mode="json")], api_version, upgrade_id
        )
        previous = await self.receipt(tenant, owner, request.operation_id, "apply", digest)
        if previous is not None:
            return previous
        self._fresh(connection, capture)
        baseline, state = await self._baseline(tenant, mapping)
        policy = await session.scalar(
            select(SourceMappingPolicy).where(
                SourceMappingPolicy.id == request.review_id,
                SourceMappingPolicy.tenant_id == tenant,
                SourceMappingPolicy.owner == owner,
                SourceMappingPolicy.mapping_id == mapping_id,
            )
        )
        now = at or datetime.now(UTC)
        if (
            policy is None
            or getattr(policy, "api_version", 1) != api_version
            or mapping.status == "retired"
            or policy.accepted_at is not None
            or policy.revision != request.expected_revision
            or policy.revision != await self.latest(tenant, mapping_id)
            or policy.review_expires_at <= now
            or policy.review_digest != request.review_digest
            or policy.policy_json.get("upgrade_operation_id") != (str(upgrade_id) if upgrade_id else None)
            or policy.policy_json.get("prepared_session_hash") != session_hash
            or not capture.processing_revision
            or policy.policy_json.get("processing_revision") != capture.processing_revision
            or policy.policy_json.get("accepted_baseline") != baseline
            or policy.authority_sha256 != capture.authority_sha256
            or tuple(policy.root_ancestry_json) != capture.root_ancestry
            or policy.policy_json.get("preview_sha256") != capture.preview_sha256
            or policy.policy_json.get("root_kind", "folder") != capture.root_kind
            or policy.policy_json.get("validation")
            != validation_reference(
                capture.validation,
                (policy.policy_json.get("validation") or {}).get("mapping_id"),
                capture.validation_mapping_revision,
            )
            or policy.policy_sha256 != policy_digest(policy.policy_json)
        ):
            raise _conflict("SOURCE_POLICY_CONFLICT")
        active = await session.scalar(
            select(SourceSyncRun.id)
            .where(
                SourceSyncRun.tenant_id == tenant,
                SourceSyncRun.mapping_id == mapping_id,
                SourceSyncRun.status.in_(ACTIVE_RUNS),
            )
            .limit(1)
        )
        if active is not None:
            raise _conflict("SOURCE_RUN_ACTIVE")
        selected = parse_mapping_policy(policy.policy_json["request"])
        if capture.preview_collisions or not capture.preview_complete:
            raise _conflict("SOURCE_MAPPING_COLLISION")
        if hold_folder_execution is not None:
            await hold_folder_execution()
        upgrading = mapping.schema_version != policy.schema_version
        if upgrading:
            if (
                (mapping.schema_version, policy.schema_version, api_version) != (1, 2, 2)
                or upgrade_limit is None
            ):
                raise _conflict("SOURCE_POLICY_UPGRADE_REQUIRED")
            if paused_proof is not None:
                await self.consume_upgrade_proof(paused_proof)
            await self._upgrade_check(
                text("SELECT koinon_adoption.authorize_upgrade(:tenant,:owner,:mapping,:policy,:bound)"),
                tenant=tenant, owner=owner, mapping=mapping.id, policy=policy.id, bound=upgrade_limit,
            )
            mapping.schema_version = policy.schema_version
        mapping.revision, mapping.status = policy.revision, "paused" if upgrading else "active"
        mapping.workspace_id, mapping.project_id, mapping.parent_id = (
            selected.destination.workspace_id,
            selected.destination.project_id,
            selected.destination.parent_id,
        )
        mapping.request_json, mapping.request_sha256 = (
            selected.model_dump(mode="json"),
            policy_digest(selected.model_dump(mode="json")),
        )
        mapping.config_fingerprint = connection.config_fingerprint
        mapping.updated_at = now
        policy.accepted_by, policy.accepted_session_hash = owner, session_hash
        policy.accepted_operation_id, policy.accepted_at = request.operation_id, now
        await session.flush()
        if state is None:
            state = SourceSyncState(
                mapping_id=mapping_id, tenant_id=tenant, accepted_policy_id=policy.id, revision=1
            )
            session.add(state)
        else:
            from koinon.integrations.content_sources.sync_scheduler_claims import clear_claim

            clear_claim(state, reset_failures=True)
            state.accepted_policy_id, state.revision = policy.id, state.revision + 1
        state.enabled, state.cursor_ciphertext = not upgrading, None
        state.next_run_at = None if upgrading else next_occurrence(selected.schedule, now)
        state.updated_at = now
        if upgrading:
            state.last_complete_check_run_id = state.last_successful_sync_run_id = None
        await session.flush()
        return await self._record(
            tenant,
            owner,
            request.operation_id,
            "apply",
            policy,
            policy.revision,
            digest,
            api_version=api_version,
        )


@service(name="content_sources.policy_service")
class SourcePolicies:
    api_version = 1
    review_page_type: type[BaseModel] = SourceReviewPage

    def _cursor_purpose(self, purpose):
        return purpose if self.api_version == 1 else "v2:" + purpose

    def _check_policy_family(self, policy):
        if getattr(policy, "api_version", 1) != self.api_version:
            raise SourceError("access_denied")

    def _selection(self, request):
        payload = request.model_dump(exclude={"operation_id", "expected_revision", "validation_id"})
        proposed = (
            FolderMappingReviewInput.model_validate(payload)
            if payload.get("schema_version") == 2
            else MappingReviewInput.model_validate(payload)
        )
        return normalize_mapping_policy(proposed, self.validations.processing)

    def __init__(
        self,
        records: SourcePolicyRepository,
        reviews: SourceMappingReviews,
        preview: SourceMappingPreview,
        sessions: SourceBrowserSessions,
        settings: ContentSourceSettings,
        validations: SourceMappingValidations,
        execution_readiness: FolderExecutionReadiness | None = None,
    ):
        self.records, self.reviews, self.preview, self.sessions = records, reviews, preview, sessions
        self.settings = settings
        self.validations = validations
        self.execution_readiness = execution_readiness
        self.paused_verifier: PausedPolicyVerifier | None = None

    def _limits(self, selected):
        self.settings.synchronization_options()
        if (
            selected.schedule.kind == "interval"
            and not self.settings.sync_min_interval_seconds
            <= selected.schedule.seconds
            <= self.settings.sync_max_interval_seconds
        ):
            raise _conflict("SOURCE_POLICY_LIMIT")

    def _processing(self, selected, policy):
        if getattr(selected, "schema_version", 1) == 2:
            try:
                require_mapping_processing(
                    selected, self.validations.processing, policy.policy_json.get("processing_revision")
                )
                current = current_folder_processing(self.validations.processing)
                modes = selected.processing_policy.processor_revisions
                return [value for value in current.processing if value.mode in modes], None
            except Exception:
                return None, "unavailable"
        values, reason = self.validations.processing.summaries()
        current = next(
            (value for value in values or () if value.mode == selected.mode and value.available), None
        )
        if current is None:
            return None, reason or "unavailable"
        if policy.policy_json.get("processing_revision") != current.revision:
            return None, "unavailable"
        return current, None

    def _review_manifest(self, policy, selected, browser_session):
        """Bind the durable operation to this review; each invocation checks the current transaction."""
        operation = policy.policy_json.get("upgrade_operation_id")
        validation = policy.policy_json.get("validation")
        if (
            not browser_session
            or not operation
            or validation is None
            or policy.accepted_at is not None
            or (policy.policy_json.get("adoption_review") or {}).get("version") != 2
        ):
            return None
        return partial(
            self.records.guarded_manifest, UUID(operation), policy.tenant_id, policy.owner, policy.mapping_id,
            UUID(validation["id"]), validation_digest(browser_session), selected.model_dump_json(),
        )

    async def review_mapping(self, actor, tenant, review_id, *, browser_session=None):
        await self.reviews.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(read_only=False):
            policy = await self.records._require_session().scalar(
                select(SourceMappingPolicy).where(
                    SourceMappingPolicy.id == review_id,
                    SourceMappingPolicy.tenant_id == tenant,
                    SourceMappingPolicy.owner == actor,
                )
            )
            if policy is None:
                raise SourceError("access_denied")
            selected = parse_mapping_policy(policy.policy_json["request"])
            await self._scope(
                actor, tenant, selected, policy.mapping_id,
                guarded_manifest=self._review_manifest(policy, selected, browser_session),
            )
            self._check_policy_family(policy)
            await self.records.require_current_upgrade(policy)
            return policy.mapping_id

    @policy_deadline
    async def items(self, actor, tenant, review_id, *, limit=25, cursor=None, browser_session=None):
        if browser_session is None:
            return await self._items(actor, tenant, review_id, limit=limit, cursor=cursor)
        selected, policy, connection, snapshot = await self._label_context(
            actor, tenant, browser_session, review_id=review_id
        )
        result = await self._items(
            actor, tenant, review_id, limit=limit, cursor=cursor, browser_session=browser_session
        )
        root, _ = await self.reviews.connections.presentation.source_root(
            actor,
            tenant,
            SimpleNamespace(
                provider=connection.provider,
                external_subject=connection.external_subject,
                external_tenant=connection.external_tenant,
                connection_id=connection.id,
                drive_id=selected.drive_id,
                root_id=selected.root_id,
            ),
            policy,
            self.reviews.connections,
            self.reviews.browser,
        )
        _, current, _, final = await self._label_context(actor, tenant, browser_session, review_id=review_id)
        if final != snapshot or current.review_digest != result.review_digest:
            raise SourceError("authority_changed")
        return result.model_copy(
            update={
                "source_root": SourceReviewRootPresentation(
                    **root.model_dump(),
                    item_id=selected.root_id,
                    kind=policy.policy_json["root_kind"],
                )
            }
        )

    async def _label_context(self, actor, tenant, browser_session, *, review_id=None, mapping_id=None):
        await self.sessions.require(actor, browser_session)
        await self.reviews.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(read_only=False, fresh=True):
            session = self.records._require_session()
            if (review_id is None) == (mapping_id is None):
                raise SourceError("access_denied")
            if review_id is not None:
                policy = await session.get(SourceMappingPolicy, review_id)
                if policy is None or (policy.tenant_id, policy.owner) != (tenant, actor):
                    raise SourceError("access_denied")
                mapping_id = policy.mapping_id
                if (
                    policy.review_expires_at <= datetime.now(UTC)
                    or policy.policy_json.get("prepared_session_hash")
                    != hashlib.sha256(browser_session.encode()).hexdigest()
                ):
                    raise SourceError("access_denied")
                if policy.revision != await self.records.latest(tenant, mapping_id):
                    raise SourceError("authority_changed")
            else:
                state = await session.get(SourceSyncState, mapping_id)
                policy = (
                    await session.get(SourceMappingPolicy, state.accepted_policy_id)
                    if state and state.tenant_id == tenant
                    else await session.scalar(
                        select(SourceMappingPolicy)
                        .where(
                            SourceMappingPolicy.tenant_id == tenant,
                            SourceMappingPolicy.mapping_id == mapping_id,
                            SourceMappingPolicy.owner == actor,
                        )
                        .order_by(SourceMappingPolicy.revision.desc())
                        .limit(1)
                    )
                )
                if policy is None or (policy.tenant_id, policy.owner) != (tenant, actor):
                    raise SourceError("access_denied")
            selected = parse_mapping_policy(policy.policy_json["request"])
            guarded_manifest = self._review_manifest(policy, selected, browser_session) if review_id else None
            await self._scope(
                actor, tenant, selected, mapping_id,
                guarded_manifest=guarded_manifest,
            )
            if review_id is not None:
                self._check_policy_family(policy)
                await self.records.require_current_upgrade(policy)
            mapping = await self.reviews.records.owned(tenant, actor, mapping_id)
            connection = await self.reviews.connections.connections.owned(
                tenant, actor, selected.connection_id
            )
            if (
                mapping is None
                or connection is None
                or connection.status != "connected"
                or connection.refresh_operation is not None
            ):
                raise SourceError("access_denied")
            if source_authority(connection) != (policy.policy_json["authority"], policy.authority_sha256):
                raise SourceError("authority_changed")
            snapshot = (
                mapping.revision,
                mapping.status,
                policy.id,
                policy.policy_sha256,
                connection.revision,
            )
            return selected, policy, connection, snapshot

    @policy_deadline
    async def excluded_items(
        self, actor, tenant, browser_session, *, review_id=None, mapping_id=None, limit=25, cursor=None
    ):
        _no_remote_unit()
        if type(limit) is not int or not 1 <= limit <= 100:
            raise SourceError("invalid_cursor")
        selected, policy, connection, snapshot = await self._label_context(
            actor, tenant, browser_session, review_id=review_id, mapping_id=mapping_id
        )
        if review_id is not None:
            scope_key = "review:" + review_id
        elif mapping_id is not None:
            scope_key = "mapping:" + mapping_id
        else:
            raise SourceError("access_denied")
        bound = {
            "session": hashlib.sha256(browser_session.encode()).hexdigest(),
            "policy": policy.policy_sha256,
        }
        vault = self.reviews.connections.vault
        offset = 0
        if cursor is not None:
            try:
                if len(cursor) > 16384:
                    raise ValueError
                payload = vault.decrypt(
                    tenant,
                    actor,
                    scope_key,
                    self._cursor_purpose("excluded-page"),
                    base64.b64decode(cursor, altchars=b"-_", validate=True),
                )
                if (
                    payload["bound"] != bound
                    or type(payload["offset"]) is not int
                    or not 0 <= payload["offset"] <= len(selected.excluded_ids)
                    or datetime.fromisoformat(payload["expires"]) <= datetime.now(UTC)
                ):
                    raise ValueError
                offset = payload["offset"]
            except Exception:
                raise SourceError("invalid_cursor") from None
        candidates = sorted(selected.excluded_ids)[offset : offset + limit]
        account = Account(connection.provider, connection.external_subject, connection.external_tenant)
        scope = SourceScope(account, selected.drive_id)
        grant = await self.reviews.connections.read_grant(actor, tenant, connection.id, account)
        if grant.revision != connection.revision:
            raise SourceError("authority_changed")
        output = []
        observed_items = {}
        async with self.reviews.browser.source(scope, _OperationToken(account, grant.token)) as adapter:
            root_proof = await FolderAncestry(adapter, scope).capture((selected.root_id,))
            if (selected.root_id, *root_proof.ancestors(selected.root_id)) != tuple(
                policy.root_ancestry_json
            ):
                raise SourceError("authority_changed")
            for identifier in candidates:
                captured = {}

                class Display:
                    def __init__(self, observations):
                        self.observations = observations

                    def remember(self, item):
                        previous = self.observations.get(item.item_id)
                        if previous is not None and previous != item:
                            raise SourceError("authority_changed")
                        self.observations[item.item_id] = item
                        return item

                    async def root(self):
                        return self.remember(await adapter.root())

                    async def get_item(self, item_id):
                        return self.remember(await adapter.get_item(item_id))

                try:
                    reader = Display(captured)
                    item = await reader.get_item(identifier)
                    if item.kind == "file" and await adapter.check_access(identifier) != item:
                        raise SourceError("authority_changed")
                    proof = await FolderAncestry(reader, scope).capture((identifier,))
                    ancestors = proof.ancestors(identifier)
                    if selected.root_id not in ancestors or item.kind not in {"file", "folder", "shortcut"}:
                        continue
                    path = (identifier, *ancestors[: ancestors.index(selected.root_id)])
                    for observed in captured.values():
                        if await adapter.get_item(observed.item_id) != observed:
                            raise SourceError("authority_changed")
                    for observed in captured.values():
                        previous = observed_items.get(observed.item_id)
                        if previous is not None and previous != observed:
                            raise SourceError("authority_changed")
                        if previous is None and len(observed_items) >= 512:
                            raise SourceError("size_exceeded")
                        observed_items[observed.item_id] = observed
                    output.append(
                        SourceExcludedItem(
                            item_id=identifier,
                            name=item.name,
                            kind=item.kind,
                            relative_path=[captured[value].name for value in reversed(path)],
                        )
                    )
                except SourceError as error:
                    if error.code == "access_denied" or error.definitive_read_denial:
                        continue
                    raise
            if await FolderAncestry(adapter, scope).capture((selected.root_id,)) != root_proof:
                raise SourceError("authority_changed")
            # Later candidates can invalidate labels already collected on this page.
            # Retain every disclosed item and ancestor until one final bounded proof.
            for observed in observed_items.values():
                if await adapter.get_item(observed.item_id) != observed:
                    raise SourceError("authority_changed")
                if observed.kind == "file" and await adapter.check_access(observed.item_id) != observed:
                    raise SourceError("authority_changed")
        await self.reviews.connections.confirm_read_grant(actor, tenant, connection.id, grant)
        _, _, _, final = await self._label_context(
            actor, tenant, browser_session, review_id=review_id, mapping_id=mapping_id
        )
        if snapshot != final:
            raise SourceError("authority_changed")
        next_offset = offset + len(candidates)
        next_cursor = None
        if next_offset < len(selected.excluded_ids):
            expiry = min(
                await self.sessions.require_with_expiry(actor, browser_session),
                datetime.now(UTC) + timedelta(minutes=15),
            )
            next_cursor = base64.urlsafe_b64encode(
                vault.encrypt(
                    tenant,
                    actor,
                    scope_key,
                    self._cursor_purpose("excluded-page"),
                    {
                        "bound": bound,
                        "offset": next_offset,
                        "expires": expiry.isoformat(),
                    },
                )
            ).decode()
        return SourceExcludedItemPage(items=output, next_cursor=next_cursor)

    async def _items(self, actor, tenant, review_id, *, limit=25, cursor=None, browser_session=None):
        _no_remote_unit()
        if type(limit) is not int or not 1 <= limit <= 100:
            raise SourceError("invalid_cursor")
        mapping_id = await self.review_mapping(actor, tenant, review_id, browser_session=browser_session)
        async with primary_authority(read_only=False):
            policy = await self.records._require_session().get(SourceMappingPolicy, review_id)
            selected = parse_mapping_policy(policy.policy_json["request"])
            guarded_manifest = self._review_manifest(policy, selected, browser_session)
            await self._scope(actor, tenant, selected, mapping_id, guarded_manifest=guarded_manifest)
            if policy.review_expires_at <= datetime.now(UTC):
                raise _conflict("SOURCE_REVIEW_EXPIRED")
        if policy.policy_json.get("validation") is not None:
            return await self._sealed_items(
                actor,
                tenant,
                browser_session,
                policy,
                selected,
                limit=limit,
                cursor=cursor,
                guarded_manifest=guarded_manifest,
            )
        offset = 0
        vault = self.reviews.connections.vault
        if cursor is not None:
            try:
                if not isinstance(cursor, str) or len(cursor) > 4096:
                    raise ValueError
                data = vault.decrypt(
                    tenant,
                    actor,
                    review_id,
                    self._cursor_purpose("review-page"),
                    base64.b64decode(cursor, altchars=b"-_", validate=True),
                )
                offset = data["offset"]
                if data["digest"] != policy.review_digest or type(offset) is not int or not 0 < offset < 100:
                    raise ValueError
            except Exception:
                raise SourceError("invalid_cursor") from None
        preview = await self.preview.capture(actor, tenant, selected, mapping_id=mapping_id)
        if preview.sha256 != policy.policy_json.get("preview_sha256"):
            raise _conflict("SOURCE_REVIEW_CHANGED")
        await self.reviews.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(read_only=False):
            await self._scope(actor, tenant, selected, mapping_id)
            connection = await self.reviews.connections.connections.owned(
                tenant, actor, selected.connection_id, lock=True
            )
            if (
                connection is None
                or connection.revision != preview.connection_revision
                or source_authority(connection)[1] != policy.authority_sha256
            ):
                raise SourceError("authority_changed")
            current = await self.records._mapping(tenant, actor, mapping_id)
            baseline, _ = await self.records._baseline(tenant, current)
            rows = list(
                (
                    await self.records._require_session().scalars(
                        select(SourceObject).where(
                            SourceObject.tenant_id == tenant,
                            SourceObject.mapping_id == mapping_id,
                            SourceObject.item_id.in_([item["item_id"] for item in preview.items]),
                        )
                    )
                ).all()
            )
            objects = {row.item_id: row for row in rows}
            values = []
            for item in preview.items[offset : offset + limit]:
                origin = objects.get(item["item_id"])
                action = (
                    "skip"
                    if item["kind"] != "file" or item["reason"]
                    else (
                        "create"
                        if origin is None or origin.published_native_version_id is None
                        else "move"
                        if origin.remote_name != item["name"]
                        or origin.remote_ancestry_json != item["ancestry"]
                        else "replace"
                    )
                )
                values.append({**item, "action": action})
            next_offset = offset + len(values)
            next_cursor = (
                base64.urlsafe_b64encode(
                    vault.encrypt(
                        tenant,
                        actor,
                        review_id,
                        self._cursor_purpose("review-page"),
                        {"digest": policy.review_digest, "offset": next_offset},
                    )
                ).decode()
                if next_offset < len(preview.items)
                else None
            )
            processing, processing_reason = self._processing(selected, policy)
            return self.review_page_type(
                review_id=review_id,
                processing=processing,
                processing_unavailable_reason=processing_reason,
                normalized_policy=selected,
                next_occurrence_at=next_occurrence(selected.schedule, datetime.now(UTC)),
                policy_revision=policy.revision,
                review_digest=policy.review_digest,
                destination=SourceDestinationPresentation(
                    segments=[
                        SourceDestinationSegment(id=segment.id, kind=segment.kind, name=segment.name)
                        for segment in reversed(
                            await self.reviews.authority.destination(
                                actor,
                                tenant,
                                selected.destination,
                                write=True,
                            )
                        )
                    ]
                ),
                expires_at=policy.review_expires_at,
                items=values,
                next_cursor=next_cursor,
                enumeration_complete=preview.complete,
                total=len(preview.items) if preview.complete else None,
                observed_count=len(preview.items),
                known_bytes=sum(item["size_bytes"] or 0 for item in preview.items if item["kind"] == "file"),
                unknown_size_count=sum(
                    item["size_bytes"] is None for item in preview.items if item["kind"] == "file"
                ),
                root_kind=policy.policy_json.get("root_kind", "folder"),
                can_apply=policy.accepted_at is None
                and processing is not None
                and not preview.collisions
                and preview.complete
                and policy.revision == await self.records.latest(tenant, mapping_id)
                and baseline == policy.policy_json.get("accepted_baseline")
                and policy.review_expires_at > datetime.now(UTC),
            )

    async def _sealed_items(
        self, actor, tenant, browser_session, policy, selected, *, limit, cursor, guarded_manifest
    ):
        if (
            not browser_session
            or policy.policy_json.get("prepared_session_hash")
            != hashlib.sha256(browser_session.encode()).hexdigest()
        ):
            raise SourceError("access_denied")
        reference = policy.policy_json["validation"]
        vault = self.reviews.connections.vault
        validation_cursor = None
        if cursor is not None:
            try:
                if not isinstance(cursor, str) or len(cursor) > 4096:
                    raise ValueError
                value = vault.decrypt(
                    tenant,
                    actor,
                    policy.id,
                    self._cursor_purpose("sealed-review-page"),
                    base64.b64decode(cursor, altchars=b"-_", validate=True),
                )
                if set(value) != {"digest", "cursor"} or value["digest"] != policy.review_digest:
                    raise ValueError
                validation_cursor = value["cursor"]
                if not isinstance(validation_cursor, str):
                    raise ValueError
            except Exception:
                raise SourceError("invalid_cursor") from None
        sealed, selected, validation_revision = await self._seal(
            actor,
            tenant,
            browser_session,
            UUID(reference["id"]),
            selected,
            mapping_id=reference["mapping_id"],
            guarded_manifest=guarded_manifest,
        )
        if reference != validation_reference(sealed, reference["mapping_id"], validation_revision):
            raise _conflict("SOURCE_REVIEW_CHANGED")
        page = await self.validations.validation_items(
            actor,
            tenant,
            browser_session,
            sealed.validation_id,
            limit=limit,
            cursor=validation_cursor,
        )
        await self.sessions.require(actor, browser_session)
        await self.reviews.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(read_only=False):
            await self._scope(actor, tenant, selected, policy.mapping_id, guarded_manifest=guarded_manifest)
            current = await self.records._require_session().scalar(
                select(SourceMappingPolicy)
                .where(
                    SourceMappingPolicy.id == policy.id,
                    SourceMappingPolicy.tenant_id == tenant,
                    SourceMappingPolicy.owner == actor,
                )
                .execution_options(populate_existing=True)
            )
            if (
                current is None
                or current.review_digest != policy.review_digest
                or current.policy_sha256 != policy_digest(current.policy_json)
                or current.review_expires_at <= datetime.now(UTC)
            ):
                raise _conflict("SOURCE_REVIEW_CHANGED")
            row = await self.validations.locked_assert_eligible(
                actor, tenant, browser_session, sealed, guarded_manifest=guarded_manifest
            )
            identities = [item.item_id for item in page.items]
            entries = {
                item.item_id: item
                for item in await self.records._require_session().scalars(
                    select(SourceMappingValidationEntry).where(
                        SourceMappingValidationEntry.tenant_id == tenant,
                        SourceMappingValidationEntry.validation_id == sealed.validation_id,
                        SourceMappingValidationEntry.item_id.in_(identities),
                    )
                )
            }
            if set(entries) != set(identities) or page.revision != sealed.revision:
                raise _conflict("SOURCE_REVIEW_CHANGED")
            values = await self.validations._namespace(row, selected, [entries[key] for key in identities])
            mapping = await self.records._mapping(tenant, actor, policy.mapping_id)
            baseline, _ = await self.records._baseline(tenant, mapping)
            destination = await self.reviews.authority.destination(
                actor, tenant, selected.destination, write=True
            )
            next_cursor = (
                base64.urlsafe_b64encode(
                    vault.encrypt(
                        tenant,
                        actor,
                        policy.id,
                        self._cursor_purpose("sealed-review-page"),
                        {"digest": policy.review_digest, "cursor": page.next_cursor},
                    )
                ).decode()
                if page.next_cursor is not None
                else None
            )
            processing, processing_reason = self._processing(selected, current)
            return self.review_page_type(
                review_id=current.id,
                processing=processing,
                processing_unavailable_reason=processing_reason,
                normalized_policy=selected,
                next_occurrence_at=next_occurrence(selected.schedule, datetime.now(UTC)),
                policy_revision=current.revision,
                review_digest=current.review_digest,
                expires_at=current.review_expires_at,
                validation_id=sealed.validation_id,
                root_kind=row.root_kind,
                items=values,
                next_cursor=next_cursor,
                enumeration_complete=True,
                total=None,
                observed_count=None,
                known_bytes=None,
                unknown_size_count=None,
                can_apply=current.accepted_at is None
                and processing is not None
                and current.revision == await self.records.latest(tenant, mapping.id)
                and baseline == current.policy_json.get("accepted_baseline"),
                destination=SourceDestinationPresentation(
                    segments=[
                        SourceDestinationSegment(id=segment.id, kind=segment.kind, name=segment.name)
                        for segment in reversed(destination)
                    ]
                ),
            )

    async def _scope(
        self, actor, tenant, request, mapping_id, *, guarded_manifest: GuardedManifest | None = None
    ):
        connection = await self.reviews.connections.connections.owned(tenant, actor, request.connection_id)
        if connection is None:
            raise SourceError("access_denied")
        await self.reviews.authority.destination(actor, tenant, request.destination, write=True)
        if mapping_id is not None:
            mapping = await self.reviews.records.owned(tenant, actor, mapping_id)
            if mapping is None:
                raise SourceError("access_denied")
            from koinon.integrations.content_sources.mapping_service import SourceMappings

            await self.reviews.authority.destination(
                actor, tenant, SourceMappings.destination(mapping), write=True
            )
            if self.api_version == 1 and getattr(mapping, "schema_version", 1) == 2:
                raise _conflict("SOURCE_API_VERSION_REQUIRED")
            if getattr(mapping, "schema_version", 1) != getattr(request, "schema_version", 1):
                if self.api_version == 2 and getattr(request, "schema_version", 1) == 2:
                    capabilities = current_folder_processing(self.validations.processing)
                    if request.processing_policy.routing_revision != capabilities.routing_revision:
                        raise JobConflict(
                            "Processing settings changed; review again.", code="SOURCE_PROCESSING_CHANGED"
                        )
                    routes = [
                        route.model_dump(mode="json")
                        for route in capabilities.routes
                        if route.format in request.processing_policy.included_formats
                    ]
                    manifest = await guarded_manifest() if guarded_manifest is not None else None
                    if manifest is None and await self.records.legacy_inputs_need_review(
                        tenant,
                        actor,
                        mapping_id,
                        limit=self.settings.sync_max_scan_items,
                        routes=routes,
                        excluded=request.excluded_ids,
                    ):
                        raise JobConflict(
                            "Review the existing imports before changing this folder’s processing policy.",
                            code="SOURCE_PUBLICATION_REVIEW_REQUIRED",
                        )
                    if mapping.status != "paused":
                        raise JobConflict(
                            "Pause the folder synchronization before reviewing a processing upgrade.",
                            code="SOURCE_POLICY_UPGRADE_REQUIRED",
                        )
                    return True
                raise _conflict("SOURCE_POLICY_UPGRADE_REQUIRED")
        return False

    async def _verify_paused(
        self, actor, tenant, browser_session, mapping_id, request, sealed, selected, purpose, upgrade_id=None
    ):
        operation = PausedPolicyOperation(
            tenant, actor, mapping_id, sealed.validation_id, UUID(request.operation_id), purpose,
            validation_digest(browser_session), selected.model_dump_json(),
        )
        if upgrade_id is not None:
            return DurablePolicyProof(upgrade_id, operation)
        async with primary_authority(read_only=False):
            await self.sessions.require(actor, browser_session)
            await self._scope(actor, tenant, selected, mapping_id)
            pending = await self.records.begin_paused(operation, self.settings.sync_max_scan_items)
        challenge_id = UUID(str(pending["challenge_id"]))
        verifier = self.paused_verifier
        for object_id in pending["object_ids"]:
            if verifier is None or not await verifier.verify(challenge_id, object_id):
                raise JobConflict(
                    "The retained files could not be verified against this folder policy.",
                    code="SOURCE_PUBLICATION_REVIEW_REQUIRED",
                )
        return challenge_id, operation

    async def _audit(self, actor, tenant, result):
        await self.reviews.authority.catalog._audit(
            actor,
            tenant,
            "source.policy." + result.action,
            result.mapping_id,
            {
                "receipt_id": result.receipt_id,
                "operation_id": result.operation_id,
                "policy_id": result.policy_id,
                "revision": result.result_policy_revision,
            },
        )

    async def _seal(
        self, actor, tenant, session, identifier, selected, *, mapping_id=None, guarded_manifest=None
    ):
        row = await self.validations._load(actor, tenant, session, identifier)
        if row.state != "complete" or not row.root_captured:
            raise _conflict("SOURCE_VALIDATION_CHANGED")
        selected = effective_selection(selected, row.root_kind)
        sealed = await self.validations.seal_for_review(
            actor,
            tenant,
            session,
            identifier,
            selected,
            mapping_id=mapping_id,
            expected_revision=row.expected_revision,
            guarded_manifest=guarded_manifest,
        )
        return sealed, selected, row.expected_revision

    async def _capture(
        self,
        actor,
        tenant,
        session,
        selected,
        row,
        proof,
        now,
        expires,
        preview,
        sealed,
        validation_revision=None,
        mapping_id=None,
        guarded_manifest=None,
    ):
        if getattr(selected, "schema_version", 1) == 2 and selected.replacement_resolutions:
            if mapping_id is None:
                raise _conflict("SOURCE_MEMBER_REVIEW_REQUIRED")
            identifiers = [value.object_id for value in selected.replacement_resolutions]
            origins = list(
                await self.records._require_session().scalars(
                    select(SourceObject)
                    .join(SourceMapping, SourceMapping.id == SourceObject.mapping_id)
                    .where(
                        SourceObject.tenant_id == tenant,
                        SourceObject.mapping_id == mapping_id,
                        SourceObject.id.in_(identifiers),
                        SourceMapping.tenant_id == tenant,
                        SourceMapping.owner == actor,
                        SourceMapping.connection_id == selected.connection_id,
                        SourceMapping.drive_id == selected.drive_id,
                        SourceMapping.root_id == selected.root_id,
                    )
                )
            )
            if len(origins) != len(identifiers):
                raise _conflict("SOURCE_MEMBER_REVIEW_REQUIRED")
            if sealed is not None:
                validation = await self.validations.locked_assert_eligible(
                    actor, tenant, session, sealed, guarded_manifest=guarded_manifest
                )
                entries = [
                    await self.validations.records.entry(validation, origin.item_id) for origin in origins
                ]
                if any(entry is None for entry in entries):
                    raise _conflict("SOURCE_MEMBER_REVIEW_REQUIRED")
                choices = {
                    entry.item_id: self.validations._decrypt(validation, "entry", entry.candidate_ciphertext)
                    for entry in entries
                }
            else:
                choices = {item["item_id"]: item for item in preview.items} if preview else {}
            if any(choices.get(origin.item_id, {}).get("resolved_mode") != "dataset" for origin in origins):
                raise _conflict("SOURCE_MEMBER_REVIEW_REQUIRED")
        root_kind = proof.root_kind(selected.root_id)
        ancestry = (selected.root_id, *proof.ancestors(selected.root_id))
        authority, sha256 = source_authority(row)
        if sealed is not None:
            if sealed_root(sealed, selected.root_id) != (root_kind, ancestry):
                raise _conflict("SOURCE_VALIDATION_CHANGED")
            await self.validations.locked_assert_eligible(
                actor, tenant, session, sealed, guarded_manifest=guarded_manifest
            )
            return PolicyCapture(
                row.revision,
                authority,
                sha256,
                ancestry,
                sealed.manifest_sha256,
                True,
                0,
                now,
                min(expires, sealed.expires_at),
                root_kind,
                sealed,
                validation_revision,
                sealed.processing_revision,
            )
        if preview is None or row.revision != preview.connection_revision:
            raise SourceError("authority_changed")
        return PolicyCapture(
            row.revision,
            authority,
            sha256,
            ancestry,
            preview.sha256,
            preview.complete,
            preview.collisions,
            now,
            expires,
            root_kind,
            processing_revision=require_mapping_processing(selected, self.validations.processing),
        )

    @policy_deadline
    async def review(
        self,
        actor,
        tenant,
        browser_session,
        request: SourcePolicyReviewInput,
        *,
        mapping_id=None,
        expected_revision=None,
        upgrade_id: UUID | None = None,
    ):
        _no_remote_unit()
        await self.sessions.require(actor, browser_session)
        digest = family_digest(
            ["review", mapping_id, expected_revision, review_payload(request)], self.api_version, upgrade_id
        )
        await self.reviews.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(read_only=False):
            upgrading = await self._scope(actor, tenant, request, mapping_id)
            previous = await self.records.receipt(tenant, actor, request.operation_id, "review", digest)
            if previous is not None:
                return previous
        self._limits(request)
        selected = self._selection(request)
        sealed, preview, validation_revision = None, None, None
        if request.validation_id is not None:
            sealed, selected, validation_revision = await self._seal(
                actor,
                tenant,
                browser_session,
                request.validation_id,
                selected,
                mapping_id=mapping_id,
            )
        else:
            preview = await self.preview.capture(actor, tenant, selected, mapping_id=mapping_id)
        paused_proof = None
        if upgrade_id is not None and (not upgrading or sealed is None):
            raise _conflict("SOURCE_POLICY_UPGRADE_REQUIRED")
        if upgrading and sealed is not None:
            paused_proof = await self._verify_paused(
                actor, tenant, browser_session, mapping_id, request, sealed, selected, "review", upgrade_id
            )
        async with self.reviews.verified(
            actor,
            tenant,
            selected,
            existing_mapping_id=mapping_id,
            before_commit=lambda: self.sessions.require(actor, browser_session),
        ) as (row, proof, _, _, now, expires):
            await self._scope(actor, tenant, request, mapping_id)
            capture = await self._capture(
                actor,
                tenant,
                browser_session,
                selected,
                row,
                proof,
                now,
                expires,
                preview,
                sealed,
                validation_revision,
                mapping_id=mapping_id,
            )
            previous = await self.records.receipt(tenant, actor, request.operation_id, "review", digest)
            result = await self.records.review(
                tenant,
                actor,
                request,
                hashlib.sha256(browser_session.encode()).hexdigest(),
                capture,
                mapping_id=mapping_id,
                expected_revision=expected_revision,
                selected=selected,
                api_version=self.api_version,
                upgrade_limit=self.settings.sync_max_scan_items,
                paused_proof=paused_proof,
            )
            if previous is None:
                await self._audit(actor, tenant, result)
            return result

    @policy_deadline
    async def apply(
        self, actor, tenant, browser_session, mapping_id, request: SourcePolicyApplyInput, *,
        upgrade_id: UUID | None = None,
    ):
        _no_remote_unit()
        await self.sessions.require(actor, browser_session)
        digest = family_digest(
            ["apply", mapping_id, request.model_dump(mode="json")], self.api_version, upgrade_id
        )
        await self.reviews.authority.catalog._refresh_managed_memberships(actor)
        async with primary_authority(read_only=False):
            mapping = await self.reviews.records.owned(tenant, actor, mapping_id)
            if mapping is None:
                raise SourceError("access_denied")
            from koinon.integrations.content_sources.mapping_service import SourceMappings

            await self.reviews.authority.destination(
                actor, tenant, SourceMappings.destination(mapping), write=True
            )
            previous = await self.records.receipt(tenant, actor, request.operation_id, "apply", digest)
            if previous is not None:
                return previous
            policy = await self.records._require_session().scalar(
                select(SourceMappingPolicy).where(
                    SourceMappingPolicy.tenant_id == tenant,
                    SourceMappingPolicy.owner == actor,
                    SourceMappingPolicy.mapping_id == mapping_id,
                    SourceMappingPolicy.id == request.review_id,
                )
            )
            if policy is None:
                raise SourceError("access_denied")
            self._check_policy_family(policy)
            selected = parse_mapping_policy(policy.policy_json["request"])
            reference = policy.policy_json.get("validation")
            guarded_manifest = None
            if upgrade_id is not None and policy.policy_json.get("upgrade_operation_id") == str(upgrade_id):
                guarded_manifest = self._review_manifest(policy, selected, browser_session)
            upgrading = await self._scope(
                actor, tenant, selected, mapping_id, guarded_manifest=guarded_manifest
            )
        hold_folder_execution = None
        if getattr(selected, "schema_version", 1) == 2:
            hold_folder_execution = await prepare_folder_execution(self.execution_readiness, selected, tenant)
        self._limits(selected)
        sealed, preview, validation_revision = None, None, None
        if reference is not None:
            sealed, selected, validation_revision = await self._seal(
                actor,
                tenant,
                browser_session,
                UUID(reference["id"]),
                selected,
                mapping_id=reference["mapping_id"],
                guarded_manifest=guarded_manifest,
            )
        else:
            preview = await self.preview.capture(actor, tenant, selected, mapping_id=mapping_id)
        paused_proof = None
        if upgrade_id is not None and (not upgrading or sealed is None):
            raise _conflict("SOURCE_POLICY_UPGRADE_REQUIRED")
        if upgrading and sealed is not None:
            paused_proof = await self._verify_paused(
                actor, tenant, browser_session, mapping_id, request, sealed, selected, "apply", upgrade_id
            )
        async with self.reviews.verified(
            actor,
            tenant,
            selected,
            existing_mapping_id=mapping_id,
            before_commit=lambda: self.sessions.require(actor, browser_session),
        ) as (row, proof, _, _, now, expires):
            await self._scope(actor, tenant, selected, mapping_id, guarded_manifest=guarded_manifest)
            if preview is not None:
                current_items = [dict(item) for item in preview.items]
                await self.preview.local_conflicts(
                    actor, tenant, selected, current_items, mapping_id=mapping_id
                )
                if any(item["collision"] != "none" for item in current_items) or not preview.complete:
                    raise _conflict("SOURCE_MAPPING_COLLISION")
            capture = await self._capture(
                actor,
                tenant,
                browser_session,
                selected,
                row,
                proof,
                now,
                expires,
                preview,
                sealed,
                validation_revision,
                mapping_id=mapping_id,
                guarded_manifest=guarded_manifest,
            )
            previous = await self.records.receipt(tenant, actor, request.operation_id, "apply", digest)
            result = await self.records.apply(
                tenant,
                actor,
                mapping_id,
                request,
                hashlib.sha256(browser_session.encode()).hexdigest(),
                capture,
                api_version=self.api_version,
                hold_folder_execution=hold_folder_execution,
                upgrade_limit=self.settings.sync_max_scan_items,
                paused_proof=paused_proof,
            )
            if previous is None:
                await self._audit(actor, tenant, result)
            return result
