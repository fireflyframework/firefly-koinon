# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Primary-transaction identity projection seam; never a canonical verifier.

The trusted publisher must flush, lock and run the original Python verifier
between capture and publish. These methods neither commit nor open another
connection. A capture grants no authority and contains no protected content.
"""

import json

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import text

from koinon.answers.release_proof_dtos import (
    MemoryIntegrityCapture,
    ReleaseAuditClaim,
    ReleaseAuditProgress,
    ReleaseCoverageCertificate,
    ReleaseProjectionClaim,
    ReleaseProjectionCoverage,
    ReleaseProjectionCursor,
    ReleaseProofCapture,
    ReleaseProofIdentity,
    ReleaseProofRequest,
)
from koinon.answers.release_proof_entities import AnswerReleaseProof


@repository(name="answers.release_proofs")
class AnswerReleaseProofRepository(Repository[AnswerReleaseProof, str]):
    async def prepare_memory_publication(self, run_id: str, worker_id: str, attempt: int) -> None:
        """Acquire revision and source fences before the caller locks chat or inserts its release."""
        await self._require_session().execute(
            text("SELECT public.koinon_prepare_memory_publication(:run,:worker,:attempt)"),
            {"run": run_id, "worker": worker_id, "attempt": attempt},
        )

    async def prepare_memory_capture(
        self,
        release_id: str,
        *,
        claim: ReleaseProjectionClaim | None = None,
        worker_id: str | None = None,
        attempt: int | None = None,
    ) -> MemoryIntegrityCapture | None:
        if (claim is None and (not worker_id or attempt is None or attempt < 1)) or (
            claim is not None and (worker_id is not None or attempt is not None)
        ):
            raise ValueError("memory preparation requires one exact publisher or maintenance capability")
        value = await self._require_session().scalar(
            text(
                "SELECT public.koinon_prepare_release_memory(:release,:job,:claim,:revision,:worker,:attempt)"
            ),
            {
                "release": release_id,
                "job": claim.job_id if claim else None,
                "claim": claim.claim_token if claim else None,
                "revision": claim.revision if claim else None,
                "worker": worker_id,
                "attempt": attempt,
            },
        )
        return MemoryIntegrityCapture.model_validate(value) if value is not None else None

    async def original_attachment_observations(self, permit, *, bodies):
        from koinon.answers.memory_origin_publication import attachment_observations
        from koinon.answers.release_proofs import _check_memory_verification_permit

        session = self._require_session()
        _check_memory_verification_permit(permit, session)
        claim = permit.maintenance
        value = await session.scalar(
            text(
                "SELECT public.koinon_prepare_memory_originals"
                "(:release,:job,:claim,:revision,:worker,:attempt,:bodies)"
            ),
            {
                "release": permit.release_id,
                "bodies": bodies,
                "job": claim.job_id if claim else None,
                "claim": claim.claim_token if claim else None,
                "revision": claim.revision if claim else None,
                "worker": permit.worker_id,
                "attempt": permit.attempt,
            },
        )
        return attachment_observations(value)

    async def original_origin_observation(self, permit, environment, *, bodies):
        from koinon.answers.release_proofs import _check_memory_verification_permit

        session = self._require_session()
        _check_memory_verification_permit(permit, session)
        claim = permit.maintenance
        return await session.scalar(
            text(
                "SELECT public.koinon_prepare_memory_origin(:release,:job,:claim,:revision,:worker,:attempt,"
                ":deployment,:managed,:issuer,:bodies)"
            ),
            {
                "release": permit.release_id,
                "job": claim.job_id if claim else None,
                "claim": claim.claim_token if claim else None,
                "revision": claim.revision if claim else None,
                "worker": permit.worker_id,
                "attempt": permit.attempt,
                "deployment": environment.deployment,
                "managed": environment.managed,
                "issuer": environment.issuer,
                "bodies": bodies,
            },
        )

    async def publish_memory_capture(self, verified) -> MemoryIntegrityCapture:
        """Consume the original verifier's one-use capability in this exact transaction."""
        from koinon.assistants.memory.integrity import _consume_verified_memory_capture, unavailable

        session = self._require_session()
        capture, origin, attachments, permit = _consume_verified_memory_capture(verified, session)
        from dataclasses import asdict

        from koinon.answers.release_proofs import _verified_original_environment

        environment = (
            _verified_original_environment(permit, verified) if origin is not None or attachments else None
        )
        if origin is not None and environment is None:
            raise unavailable()
        claim = permit.maintenance
        statement = (
            "SELECT public.koinon_publish_memory_originals"
            "(CAST(:expected AS jsonb),CAST(:translations AS jsonb),:job,:claim,:revision,:worker,:attempt)"
            if attachments or origin is not None
            else "SELECT public.koinon_publish_release_memory"
            "(CAST(:expected AS jsonb),:job,:claim,:revision,:worker,:attempt)"
        )
        value = await session.scalar(
            text(statement),
            {
                "translations": json.dumps(
                    {
                        "attachments": [item.model_dump(mode="json") for item in attachments],
                        "origin": origin.model_dump(mode="json") if origin is not None else None,
                        "environment": asdict(environment) if environment is not None else None,
                    }
                ),
                "expected": capture.model_dump_json(exclude_unset=True),
                "job": claim.job_id if claim else None,
                "claim": claim.claim_token if claim else None,
                "revision": claim.revision if claim else None,
                "worker": permit.worker_id,
                "attempt": permit.attempt,
            },
        )
        from koinon.answers.recorded_source_publication import publish_source_originals

        await publish_source_originals(session, verified, permit)
        return MemoryIntegrityCapture.model_validate(value)

    async def capture(self, release_id: str) -> ReleaseProofCapture | None:
        value = await self._require_session().scalar(
            text("SELECT public.koinon_capture_release_proof(:release_id)"), {"release_id": release_id}
        )
        return ReleaseProofCapture.model_validate(value) if value is not None else None

    async def publish(
        self, capture: ReleaseProofCapture, *, worker_id: str, attempt: int
    ) -> ReleaseProofIdentity:
        value = await self._require_session().scalar(
            text("SELECT public.koinon_publish_release_proof(:release_id,:expected,:worker,:attempt)"),
            {
                "release_id": capture.header.release_result_id,
                "expected": capture.state_sha256,
                "worker": worker_id,
                "attempt": attempt,
            },
        )
        return ReleaseProofIdentity.model_validate(value)

    async def backfill(
        self, capture: ReleaseProofCapture, *, job_id: str, claim_token: str, job_revision: int
    ) -> ReleaseProofIdentity:
        value = await self._require_session().scalar(
            text("SELECT public.koinon_backfill_release_proof(:release_id,:expected,:job,:claim,:revision)"),
            {
                "release_id": capture.header.release_result_id,
                "expected": capture.state_sha256,
                "job": job_id,
                "claim": claim_token,
                "revision": job_revision,
            },
        )
        return ReleaseProofIdentity.model_validate(value)

    async def prepare_backfill(
        self, claim: ReleaseProjectionClaim, release_id: str
    ) -> ReleaseProofCapture | None:
        """Lock retained state before verification; caller owns fences and timeouts."""
        value = await self._require_session().scalar(
            text("SELECT public.koinon_prepare_release_backfill(:release_id,:job,:claim,:revision)"),
            {
                "release_id": release_id,
                "job": claim.job_id,
                "claim": claim.claim_token,
                "revision": claim.revision,
            },
        )
        return ReleaseProofCapture.model_validate(value) if value is not None else None

    async def compare(self, requests: tuple[ReleaseProofRequest, ...]) -> tuple[ReleaseProofIdentity, ...]:
        identities = await self.compare_context(requests)
        requested = {r.release_result_id: r.source_reference_id for r in requests}
        return tuple(
            i for i in identities if requested[i.header.release_result_id] is None or i.source is not None
        )

    async def compare_context(
        self, requests: tuple[ReleaseProofRequest, ...]
    ) -> tuple[ReleaseProofIdentity, ...]:
        """Return every exact proof, including verified noncontributors to the requested source."""
        from koinon.answers.recorded_context_repository import compare_recorded_context

        return await compare_recorded_context(self, requests)

    async def claim(
        self,
        job_id: str,
        *,
        claim_token: str,
        tenant_id: str | None = None,
        coverage_epoch: str | None = None,
    ) -> ReleaseProjectionClaim:
        """Acquire in a short transaction and commit before any per-release work."""
        value = await self._require_session().scalar(
            text("SELECT public.koinon_claim_release_coverage(:job,:claim,:tenant,:epoch)"),
            {"job": job_id, "claim": claim_token, "tenant": tenant_id, "epoch": coverage_epoch},
        )
        return ReleaseProjectionClaim.model_validate(value)

    async def completed_claim_for_audit(
        self, job_id: str, tenant_id: str | None, coverage_epoch: str | None
    ) -> ReleaseProjectionClaim | None:
        """Read the existing discovery journal without creating or renewing its lease."""
        result = await self._require_session().execute(
            text(
                "SELECT j.job_id,j.projection_version,j.claim_token,j.revision,j.claim_until,"
                "j.tenant_id,j.state,c.coverage_epoch FROM public.koinon_answer_release_projection_jobs j "
                "JOIN public.koinon_answer_release_coverage_jobs c USING(job_id,projection_version) "
                "WHERE j.job_id=:job AND j.projection_version=1"
            ),
            {"job": job_id},
        )
        entry = result.mappings().one_or_none()
        if entry is None:
            return None
        if (entry["tenant_id"], entry["coverage_epoch"]) != (tenant_id, coverage_epoch):
            raise ValueError("Coverage job scope is immutable")
        return ReleaseProjectionClaim.model_validate(dict(entry)) if entry["state"] == "complete" else None

    async def candidates(
        self, claim: ReleaseProjectionClaim, *, limit: int = 25, prefer_retry: bool = False
    ) -> tuple[ReleaseProjectionCursor, ...]:
        if not 1 <= limit <= 25:
            raise ValueError("maintenance batches contain 1 to 25 releases")
        rows = await self._require_session().execute(
            text(
                "SELECT value FROM "
                "public.koinon_release_coverage_candidates(:job,:claim,:revision,:limit,:prefer_retry) value"
            ),
            {
                "job": claim.job_id,
                "claim": claim.claim_token,
                "revision": claim.revision,
                "limit": limit,
                "prefer_retry": prefer_retry,
            },
        )
        return tuple(ReleaseProjectionCursor.model_validate(row[0]) for row in rows)

    async def checkpoint(
        self, claim: ReleaseProjectionClaim, cursor: ReleaseProjectionCursor, *, outcome: str
    ) -> ReleaseProjectionClaim:
        if outcome not in {"projected", "already_present", "invalid", "blocked", "provenance_incomplete"}:
            raise ValueError("unknown maintenance outcome")
        value = await self._require_session().scalar(
            text(
                "SELECT "
                "public.koinon_checkpoint_release_coverage(:job,:claim,:revision,:release_id,:created_at,:outcome)"
            ),
            {
                "job": claim.job_id,
                "claim": claim.claim_token,
                "revision": claim.revision,
                "release_id": cursor.release_result_id,
                "created_at": cursor.created_at,
                "outcome": outcome,
            },
        )
        return ReleaseProjectionClaim.model_validate(value)

    async def defer(
        self, claim: ReleaseProjectionClaim, cursor: ReleaseProjectionCursor, *, reason: str
    ) -> ReleaseProjectionClaim:
        """Persist a known unresolved key only after its failed transaction has rolled back."""
        if reason not in {
            "contention",
            "stale_state",
            "oversize",
            "ambiguous",
            "infrastructure",
            "unprojectable",
            "database_unavailable",
            "projection_unavailable",
        }:
            raise ValueError("unknown maintenance retry reason")
        value = await self._require_session().scalar(
            text(
                "SELECT public.koinon_defer_release_projection"
                "(:job,:claim,:revision,:release,:created,:reason)"
            ),
            {
                "job": claim.job_id,
                "claim": claim.claim_token,
                "revision": claim.revision,
                "release": cursor.release_result_id,
                "created": cursor.created_at,
                "reason": reason,
            },
        )
        return ReleaseProjectionClaim.model_validate(value)

    async def coverage(self, claim: ReleaseProjectionClaim) -> ReleaseProjectionCoverage:
        value = await self._require_session().scalar(
            text("SELECT public.koinon_release_projection_coverage(:job)"), {"job": claim.job_id}
        )
        return ReleaseProjectionCoverage.model_validate(value)

    async def begin_audit(self, claim: ReleaseProjectionClaim) -> ReleaseAuditClaim | None:
        value = await self._require_session().scalar(
            text("SELECT public.koinon_begin_release_audit(:job,:token,:revision)"),
            {"job": claim.job_id, "token": claim.claim_token, "revision": claim.revision},
        )
        return ReleaseAuditClaim.model_validate(value) if value is not None else None

    async def audit_page(self, claim: ReleaseAuditClaim, *, limit: int) -> ReleaseAuditProgress:
        if not 1 <= limit <= 25:
            raise ValueError("Audit pages contain 1 to 25 releases")
        value = await self._require_session().scalar(
            text("SELECT public.koinon_page_release_audit(:job,:token,:revision,:limit)"),
            {"job": claim.job_id, "token": claim.audit_token, "revision": claim.revision, "limit": limit},
        )
        return ReleaseAuditProgress.model_validate(value)

    async def finish_audit(self, claim: ReleaseAuditClaim) -> ReleaseCoverageCertificate | None:
        value = await self._require_session().scalar(
            text("SELECT public.koinon_finish_release_audit(:job,:token,:revision)"),
            {"job": claim.job_id, "token": claim.audit_token, "revision": claim.revision},
        )
        return ReleaseCoverageCertificate.model_validate(value) if value is not None else None
