# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Product admission for deterministic, versioned semantic authoring and exact-source reads."""

import json
from datetime import UTC, datetime
from uuid import UUID

from pydantic import ValidationError
from pyfly.container import component
from pyfly.data.transaction import infrastructure_unit
from pyfly.kernel import PayloadTooLargeException

from koinon.catalog.errors import AccessDenied
from koinon.integrations.content_sources.errors import SourceError
from koinon.knowledge.adapters import native_scope
from koinon.knowledge.glossary_writes import LegacyGlossaryWriteAdmission
from koinon.knowledge.legacy_read import PARAMETERS, LegacyReadAdmission
from koinon.knowledge.metadata_authoring import StructuredMetadataInputs
from koinon.web.capabilities import CapabilityRegistry
from koinon.web.legacy_security import LegacyOperationPolicies


class SemanticInputs(StructuredMetadataInputs):
    def __init__(self, datasources, tenant, workspace, actor):
        super().__init__(datasources, tenant, workspace, actor)
        self.parent_heads: dict[tuple[str, UUID], UUID] = {}
        self.owner_grants: dict[UUID, tuple[str, str, str]] = {}

    async def admit_owner(self, knowledge, workspace, dataset, permission):
        owner = await self._owner(knowledge, workspace, dataset)
        if permission != "catalog:read":
            await knowledge._chain(
                self.actor, self.tenant, owner.catalog_id, permission, identities_only=True
            )
        grant = (permission, owner.id, owner.catalog_id)
        if self.owner_grants.setdefault(dataset, grant) != grant:
            raise AccessDenied("Semantic dataset ownership changed", code="LEGACY_SCOPE_DENIED")

    async def confirm_bindings(self, knowledge, catalog_workspace):
        await super().confirm_bindings(knowledge, catalog_workspace)
        for dataset, (permission, _, _) in self.owner_grants.items():
            await self.admit_owner(knowledge, catalog_workspace, dataset, permission)

    async def recorded_dataset(self, descriptor):
        # A no-op preserves its prior receipt. A historical command without a result ledger
        # row uses the original deterministic receipt proven by lookup_metadata_operation.
        member = descriptor.members[0]
        rows = await self._read(
            """
            SELECT CAST(p.payload_json->>'dataset_id' AS uuid) AS dataset_id
            FROM flyquery_metadata_provenance p
            WHERE p.tenant_id=:tenant AND p.workspace_id=:workspace
              AND p.entity_kind=:kind AND p.entity_id=:entity
              AND p.payload_sha256=public.koinon_json_sha256(p.payload_json)
              AND p.id=coalesce((
                SELECT r.provenance_id FROM flyquery_metadata_command_results r
                WHERE r.tenant_id=:tenant AND r.workspace_id=:workspace AND r.created_by=:actor
                  AND r.producer_kind=:producer AND r.producer_operation_id=:operation
                  AND r.producer_ordinal=0
                  AND r.entity_kind=:kind AND r.entity_id=:entity
              ), CAST(:receipt AS uuid))
            """,
            kind=member.kind,
            entity=descriptor.entity_id(0),
            actor=descriptor.actor,
            producer=descriptor.producer,
            operation=descriptor.operation,
            receipt=descriptor.provenance_id(0),
        )
        if len(rows) != 1 or rows[0]["dataset_id"] is None:
            raise AccessDenied("Semantic dataset ownership is unavailable", code="LEGACY_SCOPE_DENIED")
        return rows[0]["dataset_id"]

    async def parent(self, kind, dataset, name):
        from flyquery.core.services.metadata_provenance import MetadataManifest
        from flyquery.core.services.semantic.authored import TABLES

        rows = await self._read(
            f"""
          SELECT t.id AS entity_id,p.id,p.manifest_json FROM {TABLES[kind]} t
          JOIN flyquery_metadata_provenance p ON p.id=t.source_provenance_id
          WHERE t.tenant_id=:tenant AND t.workspace_id=:workspace AND t.dataset_id=:dataset
            AND t.name=:name AND t.status='PUBLISHED'
            AND (p.tenant_id,p.workspace_id,p.entity_kind,p.entity_id,p.semantic_version)
              =(t.tenant_id,t.workspace_id,:kind,t.id,t.current_version)
            AND p.payload_sha256=public.koinon_json_sha256(
                  public.koinon_metadata_payload(:kind,to_jsonb(t)))
          LIMIT 2
        """,
            dataset=dataset,
            name=name,
            kind=kind,
        )
        if len(rows) != 1:
            raise AccessDenied(
                "Semantic dependency is unavailable or ambiguous", code="SEMANTIC_INPUT_UNAVAILABLE"
            )
        row = rows[0]
        prior = self.parent_heads.setdefault((kind, row["entity_id"]), row["id"])
        if prior != row["id"]:
            raise AccessDenied(
                "Semantic dependency changed during admission", code="SEMANTIC_INPUT_UNAVAILABLE"
            )
        return row["id"], MetadataManifest.parse(row["manifest_json"])

    async def resolve(self, kind, dataset, definition, previous=None):
        from flyquery.core.services.metadata_provenance import MetadataManifest, TableSnapshot
        from flyquery.core.services.semantic.yaml_schema import validate_dimension_yaml, validate_metric_yaml
        from sqlglot import exp, parse_one
        from sqlglot.errors import ParseError

        parents = []
        if previous:
            rows = await self._read(
                "SELECT id,manifest_json FROM flyquery_metadata_provenance "
                "WHERE id=:id AND tenant_id=:tenant AND workspace_id=:workspace",
                id=previous,
            )
            if len(rows) != 1:
                raise AccessDenied("Semantic ancestry is unavailable", code="SEMANTIC_INPUT_UNAVAILABLE")
            parents.append((rows[0]["id"], MetadataManifest.parse(rows[0]["manifest_json"])))
        expressions = []
        if definition is not None:
            if kind == "dimension":
                expressions = [validate_dimension_yaml(definition).expr]
            else:
                metric = validate_metric_yaml(definition)
                tp = metric.type_params
                for measure in (tp.measure, tp.numerator, tp.denominator):
                    if measure:
                        expressions.append(measure.expr or measure.name)
                expressions += [value for value in (tp.filter, tp.time_column) if value]
                for group in metric.group_by:
                    if "." in group:
                        expressions.append(group)
                    else:
                        parents.append(await self.parent("dimension", dataset, group))
                for reference in tp.metrics:
                    parents.append(await self.parent("metric", dataset, reference.name))
        pins = []
        for expression in expressions:
            try:
                tree = parse_one(expression, read="duckdb")
            except ParseError as error:
                raise AccessDenied(
                    "Semantic expression cannot establish exact inputs", code="SEMANTIC_INPUT_UNAVAILABLE"
                ) from error
            if tree.find(exp.Select) or tree.find(exp.Subquery) or tree.find(exp.Star):
                raise AccessDenied(
                    "Use bounded semantic column expressions", code="SEMANTIC_INPUT_UNAVAILABLE"
                )
            for column in tree.find_all(exp.Column):
                reference = column.sql(dialect="duckdb")
                if not column.table:
                    raise AccessDenied(
                        "Qualify semantic columns with their table", code="SEMANTIC_INPUT_UNAVAILABLE"
                    )
                rows = await self._read(
                    """
                  SELECT s.dataset_id,s.table_id,s.id AS snapshot_id FROM flyquery_schema_objects o
                  JOIN flyquery_tables t ON t.id=o.table_id AND t.tenant_id=o.tenant_id
                    AND t.workspace_id=o.workspace_id AND t.current_snapshot_id=o.snapshot_id
                  JOIN flyquery_schema_snapshots s ON s.id=o.snapshot_id AND s.table_id=t.id
                    AND s.dataset_id=t.dataset_id AND s.tenant_id=t.tenant_id
                    AND s.workspace_id=t.workspace_id
                  JOIN flyquery_datasets d ON d.id=t.dataset_id AND d.tenant_id=t.tenant_id
                    AND d.workspace_id=t.workspace_id
                  WHERE o.tenant_id=:tenant AND o.workspace_id=:workspace AND t.dataset_id=:dataset
                    AND o.qualified_name=:reference AND o.kind='COLUMN' AND o.is_active AND t.is_active
                    AND s.status='READY' AND d.status='ACTIVE' LIMIT 2
                """,
                    dataset=dataset,
                    reference=reference,
                )
                if len(rows) != 1:
                    raise AccessDenied(
                        "Semantic column is unavailable or ambiguous", code="SEMANTIC_INPUT_UNAVAILABLE"
                    )
                pins.append(TableSnapshot(**rows[0]))
        return MetadataManifest.combine(pins, parents)

    async def hydrate(self, kind, receipt):
        from flyquery.core.services.semantic.authored import SemanticReadScope, read_authorized

        with native_scope("structured", self.tenant, str(self.workspace), self.actor):
            rows = await read_authorized(
                self.datasources.get("structured").sessionmaker,
                SemanticReadScope(self.tenant, self.workspace, kind, (receipt,)),
                self.tenant,
                self.workspace,
                kind,
            )
        return rows[0]


@component(name="knowledge.legacy_semantic_admission")
class LegacySemanticAdmission(LegacyGlossaryWriteAdmission):
    def __init__(
        self, read: LegacyReadAdmission, policies: LegacyOperationPolicies, capabilities: CapabilityRegistry
    ):
        self.knowledge, self.datasources = read.knowledge, read.datasources
        if not capabilities.domains.get("structured", {}).get("registered"):
            return
        for agent in ("", "/agent"):
            for kind in ("metric", "dimension"):
                base = f"{agent}/semantic/{kind}s"
                for method, suffix in [
                    ("POST", ""),
                    ("PUT", f"/{{{kind}_id}}"),
                    ("POST", f"/{{{kind}_id}}:publish"),
                    ("POST", f"/{{{kind}_id}}:retire"),
                    ("GET", ""),
                    ("GET", f"/{{{kind}_id}}"),
                    ("GET", f"/{{{kind}_id}}/history"),
                ]:
                    # Replace only this exact previously fail-closed semantic route.
                    from starlette.routing import compile_path

                    pattern = compile_path("/api/v1/structured" + base + suffix)[0].pattern
                    policies.operations[:] = [
                        p
                        for p in policies.operations
                        if not (p.method == method and p.pattern.pattern == pattern)
                    ]

                    async def verify(request, identity, tenant, workspace, parameters, kind=kind):
                        from flyquery.core.services.metadata_provenance import (
                            MetadataOperationConflict,
                            MetadataProvenanceInvalid,
                        )
                        from flyquery.core.services.semantic.errors import SemanticCompileError
                        from flyquery.web.conventions.exceptions import InvalidRequest
                        from pyfly.kernel import ConflictException

                        try:
                            return await self.verify_semantic(
                                kind, request, identity, tenant, workspace, parameters
                            )
                        except SemanticCompileError as error:
                            raise InvalidRequest("Supply a valid, safe semantic definition") from error
                        except MetadataOperationConflict as error:
                            raise ConflictException(
                                "Semantic command conflicts with its recorded revision",
                                code="SEMANTIC_REVISION_CONFLICT",
                            ) from error
                        except (SourceError, MetadataProvenanceInvalid) as error:
                            raise AccessDenied(
                                "Complete semantic source authority is unavailable",
                                code="LEGACY_SCOPE_DENIED",
                            ) from error

                    policies.register(
                        "structured",
                        method,
                        base + suffix,
                        verify,
                        "catalog:read" if method == "GET" else "catalog:write",
                        agent_scopes=(f"flyquery.semantic:{'read' if method == 'GET' else 'author'}",)
                        if agent
                        else (),
                    )

    async def payload(self, request, kind, create):
        from flyquery.interfaces import semantic
        from flyquery.web.conventions.exceptions import InvalidRequest

        body = bytearray()
        async for block in request.stream():
            body.extend(block)
            if len(body) > 65536:
                raise PayloadTooLargeException(
                    "Semantic JSON exceeds 64 KiB", code="SEMANTIC_PAYLOAD_TOO_LARGE"
                )
        request.scope["pyfly.request_body"] = bytes(body)
        model = getattr(semantic, f"Semantic{kind.title()}{'Create' if create else 'Update'}")
        try:
            value = json.loads(bytes(body))
            if not isinstance(value, dict) or set(value) - model.model_fields.keys():
                raise ValueError
            fields = model.model_validate(value).model_dump(
                mode="json", exclude_unset=not create, exclude_none=True
            )
            if not fields:
                raise ValueError
            for name, limit in [("definition_yaml", 32000), ("label", 512), ("description", 16000)]:
                if name in fields and (not isinstance(fields[name], str) or len(fields[name]) > limit):
                    raise ValueError
            return fields
        except (ValueError, ValidationError) as error:
            raise InvalidRequest("Supply bounded semantic fields only") from error

    async def verify_semantic(self, kind, request, identity, tenant, workspace, parameters):
        from flyquery.core.services.metadata_provenance import (
            MetadataAuthoring,
            MetadataManifest,
            MetadataMutation,
            lookup_metadata_operation,
        )
        from flyquery.core.services.semantic.authored import (
            SemanticReadScope,
            SemanticWriteScope,
            semantic_identity,
        )
        from pyfly.kernel import ConflictException, InvalidRequestException

        actor = identity.subject
        permission = "catalog:read" if request.method == "GET" else "catalog:write"
        chain = await self.knowledge._chain(actor, tenant, workspace, permission, identities_only=True)
        if request.method != "GET":
            await self._workspace_authority(actor, tenant, workspace)
        binding = await self.knowledge.binding(tenant, workspace, "structured", entry=chain[0])
        await self._check_workspace_owner(tenant, workspace, binding)
        native = binding.native_id
        expected = {"tenant_id": tenant, "workspace_id": workspace, **parameters}
        for name, value in request.query_params.multi_items():
            if (
                name in expected
                and value != expected[name]
                or name in PARAMETERS
                and name not in expected
                and name != "dataset_id"
            ):
                raise AccessDenied("Conflicting semantic scope", code="LEGACY_SCOPE_DENIED")
        reader = self.knowledge.source_reader.get() if self.knowledge.source_reader else None
        operation = await reader.entries(actor, tenant, (workspace,)) if reader else None
        if operation is None:
            raise AccessDenied("Source authority unavailable", code="LEGACY_SCOPE_DENIED")
        inputs = SemanticInputs(self.datasources, tenant, native, actor)
        if request.method == "GET":
            receipts, authority, limit, offset = await self.read_identities(inputs, kind, parameters, request)
            for dataset in dict.fromkeys(row["dataset_id"] for row in authority):
                await inputs.admit_owner(self.knowledge, workspace, dataset, permission)
            unique_inputs = dict.fromkeys(MetadataManifest.parse(row["manifest_json"]) for row in authority)
            binding_checks = []
            for manifest in unique_inputs:
                selection = SemanticInputs(self.datasources, tenant, native, actor)
                await selection.authorize(manifest, self.knowledge, workspace, operation)
                binding_checks.append(selection)

            async def confirm_read():
                # The native adapter calls this inside the primary, serializable source-read fence.
                entry = (
                    await self.knowledge._chain(actor, tenant, workspace, permission, identities_only=True)
                )[0]
                bound = await self.knowledge.binding(tenant, workspace, "structured", entry=entry)
                await self._check_workspace_owner(tenant, workspace, bound)
                if bound.native_id != native:
                    raise AccessDenied("Semantic workspace binding changed", code="LEGACY_SCOPE_DENIED")
                await inputs.confirm_bindings(self.knowledge, workspace)
                for selection in binding_checks:
                    await selection.confirm_bindings(self.knowledge, workspace)

            request.state.verified_semantic_read = SemanticReadScope(
                tenant,
                UUID(native),
                kind,
                tuple(row["id"] for row in receipts),
                request.url.path.endswith("/history"),
                limit,
                offset,
                confirm_read,
            )
        else:
            create = request.method == "POST" and not parameters
            fields = await self.payload(request, kind, create) if create or request.method == "PUT" else {}
            action = "create" if create else "update"
            lifecycle = (
                "publish"
                if request.url.path.endswith(":publish")
                else "retire"
                if request.url.path.endswith(":retire")
                else None
            )
            if lifecycle:
                fields = {"status": "PUBLISHED" if lifecycle == "publish" else "RETIRED"}
            try:
                operation_id = UUID(request.headers.get("idempotency-key", ""))
                if str(operation_id) != request.headers.get("idempotency-key"):
                    raise ValueError
                target = UUID(parameters[f"{kind}_id"]) if not create else None
                revision = (
                    None if create else datetime.fromisoformat(request.headers.get("if-match", "").strip('"'))
                )
                if revision is not None and revision.tzinfo is None:
                    raise ValueError
            except ValueError as error:
                raise InvalidRequestException(
                    "Supply canonical UUID Idempotency-Key and current timezone-aware If-Match",
                    code="SEMANTIC_PRECONDITION_REQUIRED",
                ) from error
            prior_revision = revision.astimezone(UTC).isoformat() if revision else None
            command = dict(
                kind=kind,
                action=action,
                target=str(target) if target else None,
                prior_revision=prior_revision,
                changes=fields,
            )
            with native_scope("structured", tenant, native, actor):
                async with infrastructure_unit(self.datasources.get("structured"), read_only=True) as session:
                    descriptor = await lookup_metadata_operation(
                        session, tenant, native, actor, "manual", operation_id, [command]
                    )
                    current = (
                        await semantic_identity(session, tenant, UUID(native), kind, target)
                        if not descriptor and target
                        else None
                    )
            if descriptor is None:
                if target and (current is None or current["updated_at"] != revision):
                    raise ConflictException("Semantic revision changed", code="SEMANTIC_REVISION_CONFLICT")
                previous = current["source_provenance_id"] if current else None
                dataset = current["dataset_id"] if current else UUID(fields["dataset_id"])
                await inputs.admit_owner(self.knowledge, workspace, dataset, permission)
                manifest = await inputs.resolve(kind, dataset, fields.get("definition_yaml"), previous)
                descriptor = MetadataAuthoring(
                    tenant,
                    native,
                    actor,
                    "manual",
                    operation_id,
                    (MetadataMutation(kind, action, target, previous, prior_revision, fields),),
                    manifest,
                )
                await inputs.authorize(manifest, self.knowledge, workspace, operation)
                async with operation.read_fence():
                    await inputs.confirm_bindings(self.knowledge, workspace)
                    old = await inputs.hydrate(kind, previous) if previous else None
                    prepared = await self.prepare(kind, fields, old, inputs, descriptor)
            else:
                dataset = await inputs.recorded_dataset(descriptor)
                await inputs.admit_owner(self.knowledge, workspace, dataset, permission)
                await inputs.authorize(descriptor.manifest, self.knowledge, workspace, operation)
                prepared = {}
            heads = tuple(
                (kind_, entity, receipt) for (kind_, entity), receipt in inputs.parent_heads.items()
            )
            request.state.verified_semantic_write = SemanticWriteScope(descriptor, prepared, heads)
            request.state.legacy_semantic_write_fence = self._write_fence(
                operation, actor, tenant, workspace, native, inputs
            )
        request.state.verified_native_workspace_id = native
        request.state.legacy_source_read_operation = operation

    async def read_identities(self, inputs, kind, parameters, request):
        from flyquery.core.services.semantic.authored import TABLES

        identifier = parameters.get(f"{kind}_id")
        try:
            target = UUID(identifier) if identifier else None
            dataset = (
                UUID(request.query_params["dataset_id"]) if "dataset_id" in request.query_params else None
            )
        except ValueError as error:
            raise AccessDenied("Invalid semantic identity", code="LEGACY_SCOPE_DENIED") from error
        history = request.url.path.endswith("/history")
        is_page = target is None or history
        limit, offset = 1, 0
        if is_page:
            from pyfly.kernel import InvalidRequestException

            try:
                limit = int(request.query_params.get("limit", 100))
                offset = int(request.query_params.get("offset", 0))
                if not 1 <= limit <= 500 or not 0 <= offset <= 2**63 - 1:
                    raise ValueError
                if any(len(request.query_params.getlist(key)) > 1 for key in ("limit", "offset")):
                    raise ValueError
            except ValueError as error:
                raise InvalidRequestException(
                    "Supply limit between 1 and 500 and a nonnegative offset", code="INVALID_SEMANTIC_PAGE"
                ) from error
        if history:
            sql = """SELECT p.id,p.manifest_json,CAST(p.payload_json->>'dataset_id' AS uuid) AS dataset_id
              FROM flyquery_semantic_versions v
              JOIN flyquery_metadata_provenance p ON p.id=v.source_provenance_id
              WHERE v.tenant_id=:tenant AND v.workspace_id=:workspace AND v.parent_id=:target AND v.kind=:kind
                AND (p.tenant_id,p.workspace_id,p.entity_kind,p.entity_id,p.semantic_version)
                  =(v.tenant_id,v.workspace_id,v.kind,v.parent_id,v.version)
                AND p.payload_json->>'definition_yaml'=v.definition_yaml
                AND p.payload_json->>'compiled_sql_template' IS NOT DISTINCT FROM v.compiled_sql_template
              ORDER BY v.version LIMIT :limit OFFSET :offset"""
        else:
            sql = f"""SELECT p.id,p.manifest_json,CAST(p.payload_json->>'dataset_id' AS uuid) AS dataset_id
              FROM {TABLES[kind]} t
              JOIN flyquery_metadata_provenance p ON p.id=t.source_provenance_id
              WHERE t.tenant_id=:tenant AND t.workspace_id=:workspace
                AND (CAST(:target AS uuid) IS NULL OR t.id=:target)
                AND (CAST(:dataset AS uuid) IS NULL OR t.dataset_id=:dataset)
                AND (CAST(:status AS text) IS NULL OR t.status=:status)
                AND (p.tenant_id,p.workspace_id,p.entity_kind,p.entity_id,p.semantic_version)
                  =(t.tenant_id,t.workspace_id,:kind,t.id,t.current_version)
                AND p.payload_sha256=public.koinon_json_sha256(
                  public.koinon_metadata_payload(:kind,to_jsonb(t)))
              ORDER BY t.name,t.id LIMIT :limit OFFSET :offset"""
        rows = await inputs._read(
            sql,
            target=target,
            dataset=dataset,
            status=request.query_params.get("status"),
            kind=kind,
            limit=limit,
            offset=offset,
        )
        if target and not rows:
            if history and offset:
                # Admit the parent before revealing that a known history page is empty.
                parents = await inputs._read(
                    f"""SELECT p.id,p.manifest_json,CAST(p.payload_json->>'dataset_id' AS uuid) AS dataset_id
              FROM {TABLES[kind]} t
                      JOIN flyquery_metadata_provenance p ON p.id=t.source_provenance_id
                      WHERE t.tenant_id=:tenant AND t.workspace_id=:workspace AND t.id=:target
                        AND (p.tenant_id,p.workspace_id,p.entity_kind,p.entity_id,p.semantic_version)
                          =(t.tenant_id,t.workspace_id,:kind,t.id,t.current_version)
                        AND p.payload_sha256=public.koinon_json_sha256(
                            public.koinon_metadata_payload(:kind,to_jsonb(t)))""",
                    target=target,
                    kind=kind,
                )
                if parents:
                    return [], parents, limit, offset
            raise AccessDenied("Complete semantic read provenance unavailable", code="LEGACY_SCOPE_DENIED")
        return rows, rows, limit if is_page else None, offset

    async def prepare(self, kind, fields, old, inputs, descriptor):
        from flyquery.core.services.semantic.compiler import SemanticCompiler
        from flyquery.core.services.semantic.firewall import assert_safe_dimension_expr, assert_safe_template
        from flyquery.core.services.semantic.semantic_dimensions_service import _compile_dimension
        from flyquery.core.services.semantic.yaml_schema import validate_dimension_yaml, validate_metric_yaml

        values = {**(old or {}), **fields}
        prepared = dict(fields)
        if kind == "dimension":
            dimension = validate_dimension_yaml(values["definition_yaml"])
            prepared["dimension_type"] = dimension.type
            label, description, metadata = dimension.label, dimension.description, {}
            if values.get("status") == "PUBLISHED":
                compiled = _compile_dimension(dimension)
                assert_safe_dimension_expr(compiled)
                prepared["compiled_sql_template"] = compiled
        else:
            metric = validate_metric_yaml(values["definition_yaml"])
            prepared["metric_type"] = metric.type.upper()
            label, description, metadata = metric.label, metric.description, metric.meta

            async def published(parent_kind, name):
                dataset = UUID(str(values["dataset_id"]))
                receipt, pinned = await inputs.parent(parent_kind, dataset, name)
                if receipt not in descriptor.manifest.provenance_ids:
                    raise AccessDenied(
                        "Semantic dependency changed before compilation", code="SEMANTIC_INPUT_UNAVAILABLE"
                    )
                row = await inputs.hydrate(parent_kind, receipt)
                if parent_kind == "metric":
                    definition = validate_metric_yaml(row["definition_yaml"])
                    dependencies = [("metric", ref.name) for ref in definition.type_params.metrics]
                    dependencies += [
                        ("dimension", group) for group in definition.group_by if "." not in group
                    ]
                    for dependency_kind, dependency_name in dependencies:
                        dependency, _ = await inputs.parent(dependency_kind, dataset, dependency_name)
                        if dependency not in pinned.provenance_ids:
                            raise AccessDenied(
                                "A published metric dependency changed", code="SEMANTIC_INPUT_UNAVAILABLE"
                            )
                return row

            if metric.type == "derived":
                compiled = await SemanticCompiler.compile_derived(
                    metric, lambda name: published("metric", name)
                )
                if values.get("status") == "PUBLISHED":
                    prepared["compiled_sql_template"] = compiled
            elif values.get("status") == "PUBLISHED":
                dimensions = {}
                for name in metric.group_by:
                    if "." not in name:
                        dimensions[name] = (await published("dimension", name))["compiled_sql_template"]
                compiled = SemanticCompiler.compile(
                    metric, resolve_dimension=lambda name, dataset=None: dimensions[name]
                )
                assert_safe_template(compiled)
                prepared["compiled_sql_template"] = compiled
        if not old:
            prepared.update(
                label=fields.get("label") or label,
                description=fields.get("description") or description,
                metadata_json=metadata,
                status="DRAFT",
            )
        elif kind == "metric" and "definition_yaml" in fields:
            prepared["metadata_json"] = metadata
        return prepared
