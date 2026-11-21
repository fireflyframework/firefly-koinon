# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Authorize both principals against verified retained result and Memory identities."""

from contextlib import nullcontext

from pyfly.security.context import SecurityContext
from pyfly.security.context_holder import SecurityContextHolder

from koinon.evidence.access import unavailable
from koinon.evidence.dtos import SourceReference
from koinon.security.authority import primary_authority


def owner_context(owner, token=None):
    issuer, _, subject = owner.partition("|")
    if not issuer or not subject:
        raise unavailable()
    attributes = {"iss": issuer, "sub": subject}
    if token:
        attributes["koinon_token_id"] = token
    return SecurityContextHolder.using(SecurityContext(user_id=subject, attributes=attributes))


class RecordedRecipientPolicy:
    def __init__(self, owner_policy, access):
        self.owner_policy, self.access = owner_policy, access

    @staticmethod
    async def authorize_assets(catalog, subject, tenant, assets, permission):
        workspaces = set()
        for key in sorted(assets):
            entry = await catalog.get_identity(subject, tenant, key)
            if entry.kind == "knowledge_item":
                # Curated roots require independent original source attestations.
                raise unavailable()
            workspaces.add(entry.workspace_id)
        if permission != "catalog:read":
            for workspace in workspaces:
                await catalog.authorize(subject, tenant, permission, workspace)

    async def observe(self, request):
        if not request.transfer or request.release is None or request.release[0] != "share":
            raise unavailable()
        if any(group.links for proof in request.proofs for group in proof.memory_attachments):
            raise unavailable()
        access = self.access.get() if self.access else None
        if access is None:
            raise unavailable()
        memory = self.owner_policy.memory.get()
        caller_context = SecurityContextHolder.get_context()
        caller = caller_context.attributes.get("koinon_token_id") if caller_context else None
        source = request.requested_source
        ref = SourceReference(
            id=source.source_reference_id,
            title="Recorded document",
            **source.model_dump(exclude={"source_reference_id", "supporting_result_ids"}),
        )
        supported = set()
        exact_identity = source.model_dump(exclude={"supporting_result_ids"})
        for proof in request.proofs:
            if proof.source is not None:
                if proof.source.model_dump(exclude={"supporting_result_ids"}) != exact_identity:
                    raise unavailable()
                supported.update(proof.source.supporting_result_ids)
                if len(supported) > 2000:
                    raise unavailable()
        if not set(source.supporting_result_ids).issubset(supported):
            raise unavailable()
        async with primary_authority(fresh=True):
            with owner_context(request.owner) if request.owner != request.reader_subject else nullcontext():
                evidence = await self.owner_policy.owner_evidence(
                    request,
                    memory,
                    requested_part=source,
                    supporting_result_ids=tuple(sorted(supported))
                    if supported != set(source.supporting_result_ids)
                    else None,
                )
            manifests = tuple(p.memory.manifest for p in request.proofs if p.memory.manifest)
            tokens = {item.origin_token_id for item in (*evidence, *manifests)}
            tokens.update(row.payload.get("origin_token_id") for item in evidence for row in item.results)
            tokens.update(request.originating_token_ids)
            if len(tokens - {None}) > 200:
                raise unavailable()
            origins = tuple(sorted(tokens - {None}))
            if (origins or caller or request.creator_token_id) and memory.catalog.restriction is None:
                raise unavailable()
            await access.check(
                request.reader_subject,
                request.tenant_id,
                (ref,),
                permission="shares:read",
                owner_subject=request.owner,
                originating_token_ids=origins,
                creator_token_id=request.creator_token_id,
                creator_permission="shares:write",
                identities_only=True,
            )
            # Retained share origins can include credentials absent from the selected result rows.
            # Reapply their actual asset and workspace restrictions to the part being disclosed.
            for token in request.originating_token_ids:
                with owner_context(request.owner, token):
                    await memory.catalog.get_identity(request.owner, request.tenant_id, source.asset_id)
            assets = {key for item in (*evidence, *manifests) for key in item.asset_ids}
            assets.add(source.asset_id)
            for manifest in manifests:
                scope = manifest.knowledge_scope
                manifest_assets = set(manifest.asset_ids) | set(scope.asset_ids or ())
                manifest_assets.update(
                    key for key in (scope.workspace_id, scope.project_id, scope.collection_id) if key
                )
                assets.update(manifest_assets)
                if manifest.origin_token_id:
                    with owner_context(request.owner, manifest.origin_token_id):
                        await self.authorize_assets(
                            memory.catalog, request.owner, request.tenant_id, manifest_assets, "catalog:read"
                        )
            if len(assets) > 512:
                raise unavailable()
            with owner_context(request.owner) if request.owner != request.reader_subject else nullcontext():
                await self.authorize_assets(
                    memory.catalog, request.owner, request.tenant_id, assets, "catalog:read"
                )
            await self.authorize_assets(
                memory.catalog, request.reader_subject, request.tenant_id, assets, "shares:read"
            )
            additional_tokens = set(origins)
            if request.creator_token_id:
                additional_tokens.add(request.creator_token_id)
                with owner_context(request.owner, request.creator_token_id):
                    await self.authorize_assets(
                        memory.catalog, request.owner, request.tenant_id, assets, "shares:write"
                    )
            return await memory.authority_repository.recorded_current_stamp(
                memory.catalog.effective_membership_rows(),
                caller,
                memory.deployment_digest(),
                evidence,
                reader_subject=request.reader_subject,
                release=request.release,
                additional_token_ids=tuple(sorted(additional_tokens)),
                additional_asset_ids=tuple(sorted(assets)),
            )
