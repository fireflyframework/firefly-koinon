# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Authorize retained owner results and their active or historical remembered dependencies."""

from types import SimpleNamespace

from pyfly.security.context_holder import SecurityContextHolder

from koinon.assistants.memory.projections import MemoryCurrentEvidence
from koinon.assistants.memory.recorded import RecordedMemoryRequest
from koinon.assistants.memory.recorded_attachments import authorize_recorded_attachments
from koinon.evidence.access import unavailable
from koinon.security.authority import primary_authority


class RecordedOwnerCurrentPolicy:
    def __init__(self, memory, repository):
        self.memory, self.repository = memory, repository

    async def observe(self, request: RecordedMemoryRequest) -> str:
        if (
            request.owner != request.reader_subject
            or request.transfer
            or any(proof.memory is None for proof in request.proofs)
        ):
            raise unavailable()
        memory = self.memory.get()
        context = SecurityContextHolder.get_context()
        caller = context.attributes.get("koinon_token_id") if context else None
        async with primary_authority(fresh=True):
            evidence = await self.owner_evidence(request, memory)
            return await memory.authority_repository.recorded_current_stamp(
                memory.catalog.effective_membership_rows(), caller, memory.deployment_digest(), evidence
            )

    async def owner_evidence(self, request, memory, *, requested_part=None, supporting_result_ids=None):
        selected = {proof.header.run_id: proof.header.generation_id for proof in request.proofs}
        if any(selected[proof.header.run_id] != proof.header.generation_id for proof in request.proofs):
            raise unavailable()
        assistants = memory.assistants.get()
        evidence = await self.repository.recorded_current_evidence(
            request.owner,
            request.tenant_id,
            selected,
            **({"requested_part": requested_part} if requested_part is not None else {}),
            **({"supporting_result_ids": supporting_result_ids} if supporting_result_ids is not None else {}),
        )
        for current in evidence:
            await assistants.thread_identity(request.owner, request.tenant_id, current.thread_id)
            await assistants.validate_scope(request.owner, request.tenant_id, current.scope)
            await assistants.authorize_results(
                request.owner,
                request.tenant_id,
                current.run_id,
                require_memory=False,
                result_rows=current.results,
                identities_only=True,
            )
        if request.transfer:
            selected_ids = {b.run_id: {pin.id for pin in b.results} for b in request.expected_bindings}
            observed = {item.run_id: {row.id for row in item.results} for item in evidence}
            if observed != selected_ids:
                raise unavailable()
        history = await self._remembered(request, memory, assistants, {v.run_id: v for v in evidence})
        return (*evidence, *history)

    async def _remembered(self, request, memory, assistants, current):
        histories = [proof for proof in request.proofs if proof.memory_branch in {"historical", "active"}]
        pins = tuple(
            pin for proof in histories for dep in proof.memory.dependencies for pin in dep.result_pins
        )
        if pins and any(proof.memory_branch == "historical" for proof in histories):
            from koinon.answers.recorded_source_replay import authorize_historical_part

            results, originals = await self.repository.recorded_replay_results(
                request.owner, request.tenant_id, pins, historical=(histories, request.requested_source)
            )
            await authorize_historical_part(request, originals)
        else:
            results = (
                await self.repository.recorded_replay_results(request.owner, request.tenant_id, pins)
                if pins
                else {}
            )
        evidence = []
        for proof in histories:
            manifest = proof.memory.manifest
            if manifest is None:
                raise unavailable()
            scope = manifest.knowledge_scope.model_dump(mode="json", exclude_none=True)
            await assistants.validate_scope(request.owner, request.tenant_id, scope)
            value = SimpleNamespace(subject=request.owner, tenant_id=request.tenant_id, knowledge_scope=scope)
            active = None
            if proof.memory_branch == "active" and manifest.has_turns:
                if proof.memory_origin is None:
                    raise unavailable()
                run_ids = tuple(dict.fromkeys(dep.run_id for dep in proof.memory.dependencies))
                context, candidates, latest, generations = await memory.repository.recorded_active_inputs(
                    request.owner, request.tenant_id, manifest.thread_id, run_ids
                )
                await memory._validate_memory_policy(manifest, context_identity=context)
                active = candidates, latest, generations
            elif proof.memory_branch == "active" and proof.memory.dependencies:
                raise unavailable()
            attachments = {group.dependency_run_id: group for group in proof.memory_attachments}
            dependencies = proof.memory.dependencies
            if set(attachments) != {dep.run_id for dep in dependencies} or len(attachments) != len(
                proof.memory_attachments
            ):
                raise unavailable()
            for dep in dependencies:
                await authorize_recorded_attachments(
                    assistants._attachment_access(), manifest, dep, attachments[dep.run_id]
                )
                rows = tuple(results[p.id] for p in dep.result_pins)
                await assistants.thread_identity(request.owner, request.tenant_id, dep.thread_id)
                if active is None:
                    await memory._authorize_replay_dependency(value, dep, rows, identities_only=True)
                else:
                    candidates, latest, generations = active
                    candidate = candidates[dep.run_id]
                    memory._validate_candidate(manifest, dep, candidate, current[manifest.run_id].scope)
                    if (
                        dep.answer_included
                        or generations[dep.run_id] != dep.generation_id
                        or tuple(sorted(r.id for r in latest[dep.run_id].results))
                        != tuple(p.id for p in dep.result_pins)
                    ):
                        raise unavailable()
                    await assistants.validate_scope(request.owner, request.tenant_id, candidate.scope)
                    await assistants.authorize_results(
                        request.owner,
                        request.tenant_id,
                        dep.run_id,
                        require_memory=False,
                        result_rows=rows,
                        identities_only=True,
                    )
                assets = set(manifest.asset_ids) | set(scope.get("asset_ids", ()))
                assets.update(
                    scope[key] for key in ("workspace_id", "project_id", "collection_id") if key in scope
                )
                assets.update(key for row in rows for key in row.payload["asset_ids"])
                evidence.append(
                    MemoryCurrentEvidence(
                        dep.run_id,
                        dep.thread_id,
                        request.owner,
                        request.tenant_id,
                        scope,
                        dep.origin_token_id,
                        rows,
                        tuple(sorted(assets)),
                    )
                )
        return tuple(evidence)
