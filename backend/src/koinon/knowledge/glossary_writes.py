# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded original glossary writes keep the original native service and database transaction."""

import json
from contextlib import asynccontextmanager
from datetime import UTC
from uuid import UUID

from pydantic import ValidationError
from pyfly.container import component
from pyfly.data.transaction import infrastructure_unit
from pyfly.kernel import PayloadTooLargeException

from koinon.catalog.errors import AccessDenied, InvalidHierarchy
from koinon.integrations.content_sources.errors import SourceError
from koinon.knowledge.adapters import native_scope
from koinon.knowledge.legacy_read import PARAMETERS, LegacyReadAdmission
from koinon.web.capabilities import CapabilityRegistry
from koinon.web.legacy_security import LegacyOperationPolicies

GLOSSARY_WRITES = (
    ("POST", "/glossary"),
    ("PUT", "/glossary/{term_id}"),
    ("DELETE", "/glossary/{term_id}"),
    ("POST", "/agent/glossary"),
    ("PUT", "/agent/glossary/{term_id}"),
    ("DELETE", "/agent/glossary/{term_id}"),
)
ALIASES = {
    "synonyms": "synonyms_json",
    "tags": "tags_json",
    "related_columns": "related_columns_json",
    "related_metrics": "related_metrics_json",
}
ARRAYS = tuple(ALIASES.values())


@component(name="knowledge.legacy_glossary_write_admission")
class LegacyGlossaryWriteAdmission:
    def __init__(
        self, read: LegacyReadAdmission, policies: LegacyOperationPolicies, capabilities: CapabilityRegistry
    ):
        self.knowledge, self.datasources = read.knowledge, read.datasources
        if capabilities.domains.get("structured", {}).get("registered"):
            for method, path in GLOSSARY_WRITES:
                policies.register(
                    "structured",
                    method,
                    path,
                    self.verify,
                    "catalog:write",
                    agent_scopes=("flyquery.semantic:author",) if path.startswith("/agent/") else (),
                )

    async def _payload(self, request):
        from flyquery.core.services.glossary.errors import GlossaryPayloadInvalid
        from flyquery.interfaces.glossary import GlossaryTermCreate, GlossaryTermUpdate

        body = bytearray()
        async for block in request.stream():
            body.extend(block)
            if len(body) > 65536:
                raise PayloadTooLargeException(
                    "Glossary JSON exceeds 64 KiB", code="GLOSSARY_PAYLOAD_TOO_LARGE"
                )
        raw = bytes(body)
        request.scope["pyfly.request_body"] = raw
        try:
            value = json.loads(raw.decode("utf-8"))
        except UnicodeDecodeError as error:
            raise GlossaryPayloadInvalid("Supply UTF-8 glossary JSON") from error
        allowed = {"definition", *ALIASES, *ARRAYS} | ({"term"} if request.method == "POST" else set())
        if (
            not isinstance(value, dict)
            or set(value) - allowed
            or any(alias in value and field in value for alias, field in ALIASES.items())
        ):
            raise GlossaryPayloadInvalid("Use only glossary fields and one spelling per field")
        try:
            model = (GlossaryTermCreate if request.method == "POST" else GlossaryTermUpdate).model_validate(
                value, strict=True
            )
        except ValidationError as error:
            raise GlossaryPayloadInvalid("Supply valid glossary text and string arrays") from error
        fields = model.model_dump(exclude_unset=request.method != "POST", exclude_none=True)
        if request.method == "PUT" and not fields:
            raise GlossaryPayloadInvalid("Supply at least one glossary field to update")
        for name, maximum in (("term", 512), ("definition", 16000)):
            field = fields.get(name)
            if field is not None and (not field.strip() or len(field) > maximum):
                raise GlossaryPayloadInvalid("Glossary term/definition exceeds its text bounds")
        for name in ARRAYS:
            field = fields.get(name)
            if field is not None and (
                len(field) > 64 or any(not item.strip() or len(item) > 512 for item in field)
            ):
                raise GlossaryPayloadInvalid(
                    "Use up to 64 nonempty strings of 512 characters per glossary array",
                )
        return fields

    async def _operation(self, tenant, workspace, actor, identifier, command):
        from flyquery.core.services.glossary.errors import GlossaryRevisionConflict
        from flyquery.core.services.metadata_provenance import (
            MetadataOperationConflict,
            lookup_metadata_operation,
        )

        with native_scope("structured", tenant, workspace, actor):
            async with infrastructure_unit(self.datasources.get("structured"), read_only=True) as session:
                try:
                    return await lookup_metadata_operation(
                        session,
                        tenant,
                        workspace,
                        actor,
                        "manual",
                        identifier,
                        [command],
                    )
                except MetadataOperationConflict as error:
                    raise GlossaryRevisionConflict() from error

    async def _term(self, tenant, workspace, actor, identifier):
        from flyquery.core.services.glossary.authored import authored_term

        try:
            identifier = UUID(identifier)
        except ValueError as error:
            raise AccessDenied("Unknown glossary term", code="LEGACY_SCOPE_DENIED") from error
        with native_scope("structured", tenant, workspace, actor):
            async with infrastructure_unit(self.datasources.get("structured"), read_only=True) as session:
                return await authored_term(session, tenant, UUID(workspace), identifier)

    async def _workspace_authority(self, actor, tenant, workspace):
        chain = await self.knowledge._chain(actor, tenant, workspace, "catalog:write", identities_only=True)
        if chain[0].kind != "workspace":
            raise InvalidHierarchy("Select a canonical workspace", code="INVALID_WORKSPACE")
        restriction = self.knowledge.catalog.restriction
        grant = await restriction.grant(actor) if restriction else None
        if grant is not None and grant.asset_ids is not None:
            raise AccessDenied(
                "Workspace glossary writes cannot project an exact-asset token", code="TOKEN_SCOPE_DENIED"
            )
        return chain[0]

    async def _check_workspace_owner(self, tenant, workspace, binding):
        owners = await self.knowledge.bindings.find_all(
            tenant_id=tenant, domain="structured", entity_kind="workspace", native_id=binding.native_id
        )
        if len(owners) != 1 or owners[0].catalog_id != workspace:
            raise AccessDenied("Structured workspace ownership is ambiguous", code="LEGACY_SCOPE_DENIED")

    @asynccontextmanager
    async def _write_fence(self, operation, actor, tenant, workspace, native_workspace, inputs):
        await operation.release()
        async with operation.local_fence():
            entry = await self._workspace_authority(actor, tenant, workspace)
            binding = await self.knowledge.binding(tenant, workspace, "structured", entry=entry)
            await self._check_workspace_owner(tenant, workspace, binding)
            if binding.native_id != native_workspace:
                raise AccessDenied("Glossary workspace binding changed", code="LEGACY_SCOPE_DENIED")
            await inputs.confirm_bindings(self.knowledge, workspace)
            yield

    async def verify(self, request, identity, tenant, workspace, parameters):
        from flyquery.core.services.glossary.authored import GlossaryWriteScope
        from flyquery.core.services.glossary.errors import (
            GlossaryPayloadInvalid,
            GlossaryRevisionConflict,
            GlossaryRevisionRequired,
        )
        from flyquery.core.services.metadata_provenance import MetadataAuthoring, MetadataMutation
        from flyquery.web.conventions.glossary_revisions import expected_glossary_revision

        from koinon.knowledge.metadata_authoring import StructuredMetadataInputs

        actor = identity.subject
        entry = await self._workspace_authority(actor, tenant, workspace)
        expected = {"tenant_id": tenant, "workspace_id": workspace, **parameters}
        for name, value in request.query_params.multi_items():
            if (name in PARAMETERS or name in expected) and expected.get(name) != value:
                raise AccessDenied("Conflicting glossary scope", code="LEGACY_SCOPE_DENIED")
        fields = await self._payload(request) if request.method != "DELETE" else {}
        try:
            operation_id = UUID(request.headers.get("idempotency-key", ""))
            if str(operation_id) != request.headers.get("idempotency-key"):
                raise ValueError
        except ValueError as error:
            raise GlossaryPayloadInvalid("Supply a canonical UUID Idempotency-Key") from error
        reader = self.knowledge.source_reader.get() if self.knowledge.source_reader is not None else None
        try:
            operation = await reader.entries(actor, tenant, (workspace,)) if reader else None
        except SourceError as error:
            raise AccessDenied(
                "Current workspace authorization is unavailable", code="LEGACY_SCOPE_DENIED"
            ) from error
        if operation is None:
            raise AccessDenied("Current workspace authorization is unavailable", code="LEGACY_SCOPE_DENIED")
        try:
            binding = await self.knowledge.binding(tenant, workspace, "structured", entry=entry)
        except AccessDenied as error:
            if error.code != "BINDING_UNAVAILABLE" or request.method != "POST":
                raise
            # Creating a native workspace needs its canonical name after source authorization.
            entry = await self.knowledge.catalog.get(actor, tenant, workspace)
            binding = await self.knowledge._workspace(actor, tenant, entry, "structured")
        await self._check_workspace_owner(tenant, workspace, binding)
        native_workspace = binding.native_id
        revision = None
        if request.method != "POST":
            revision = expected_glossary_revision(request)
            if revision is None:
                raise GlossaryRevisionRequired()
        try:
            target = UUID(parameters["term_id"]) if request.method != "POST" else None
        except ValueError as error:
            raise GlossaryPayloadInvalid("Supply a valid glossary term identity") from error
        action = {"POST": "create", "PUT": "update", "DELETE": "delete"}[request.method]
        command = {
            "kind": "glossary",
            "action": action,
            "target": str(target) if target else None,
            "prior_revision": revision.astimezone(UTC).isoformat() if revision else None,
            "changes": fields,
        }
        descriptor = await self._operation(tenant, native_workspace, actor, operation_id, command)
        inputs = StructuredMetadataInputs(self.datasources, tenant, native_workspace, actor)
        receipt = None
        if descriptor is not None:
            receipt = descriptor.members[0].prior_provenance
        elif request.method != "POST":
            term = await self._term(tenant, native_workspace, actor, parameters["term_id"])
            if term is None:
                raise AccessDenied(
                    "Workspace-authored glossary provenance is unavailable", code="LEGACY_SCOPE_DENIED"
                )
            if revision != term["updated_at"]:
                raise GlossaryRevisionConflict()
            receipt = term["source_provenance_id"]
        if descriptor is None:
            manifest = await inputs.glossary(
                fields.get("related_columns_json", ()),
                fields.get("related_metrics_json", ()),
                previous=receipt,
            )
            descriptor = MetadataAuthoring(
                tenant,
                native_workspace,
                actor,
                "manual",
                operation_id,
                (MetadataMutation(**command, prior_provenance=receipt),),
                manifest,
            )
        try:
            await inputs.authorize(descriptor.manifest, self.knowledge, workspace, operation)
        except SourceError as error:
            raise AccessDenied(
                "Current source authorization is unavailable", code="LEGACY_SCOPE_DENIED"
            ) from error
        request.state.verified_glossary_write = GlossaryWriteScope(
            tenant,
            native_workspace,
            actor,
            receipt,
            descriptor,
        )
        request.state.verified_native_workspace_id = native_workspace
        request.state.legacy_source_read_operation = operation
        request.state.legacy_glossary_write_fence = self._write_fence(
            operation, actor, tenant, workspace, native_workspace, inputs
        )
