# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Fixed generation lookup and stored-query back references on the native primary store."""

import json

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository, transactional
from pyfly.data.transaction import Propagation
from sqlalchemy import Text, case, cast, exists, func, or_, select, text

from koinon.answers.recorded_source_requested import REQUESTED_PART_MATCH, requested_parameters
from koinon.answers.release_proof_dtos import MemoryIntegrityScope
from koinon.assistants.entities import ChatRun, ChatThread, ToolResult
from koinon.assistants.memory.entities import ChatMemoryManifest
from koinon.assistants.memory.projections import MemoryCurrentEvidence, MemoryCurrentResult
from koinon.assistants.memory.recorded_projection import result_fields, scope_fields
from koinon.assistants.memory.repositories import authority_bytes, payload_bytes
from koinon.catalog.errors import AccessDenied
from koinon.evidence.access import unavailable as recorded_unavailable

MAX_EGRESS_BYTES = 32 * 1024 * 1024


@repository(name="assistants.memory_egress_repository")
class MemoryEgressRepository(Repository[ChatMemoryManifest, str]):
    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def recorded_replay_results(self, owner, tenant_id, pins, *, historical=None):
        """Read only authorization fields from exact original pins without embedded sources."""
        if len(pins) > 2000:
            raise recorded_unavailable()
        expected = {pin.id: pin for pin in pins}
        if any(expected[p.id] != p for p in pins):
            raise recorded_unavailable()
        if not expected:
            return {} if historical is None else ({}, ())
        session = self._require_session()
        if session.get_bind().dialect.name != "postgresql":
            raise recorded_unavailable()
        extra_parameters = {}
        original_comparison = "NULL::jsonb"
        qualified = "false"
        if historical is not None:
            from koinon.answers.recorded_source_replay import historical_originals

            proofs, requested = historical
            wanted = historical_originals(proofs)
            if set(expected) != {v["id"] for v in wanted}:
                raise recorded_unavailable()
            eligible = {
                v["id"] for v in historical_originals([p for p in proofs if p.memory_branch == "historical"])
            }
            ineligible = {
                v["id"] for v in historical_originals([p for p in proofs if p.memory_branch != "historical"])
            }
            extra_parameters = {
                "candidates": json.dumps(wanted),
                "requested": requested_parameters(requested)["requested"],
                "eligible": json.dumps(sorted(eligible - ineligible)),
            }
            original_comparison = """public.koinon_compare_recorded_part_originals(:owner,:tenant,
                                      CAST(:candidates AS jsonb), CAST(:requested AS jsonb))"""
            qualified = """id IN (SELECT value FROM jsonb_array_elements_text(CAST(:eligible AS jsonb)))
                            AND observed IS NOT NULL"""
        statement = text(f"""
            WITH wanted AS MATERIALIZED (
                SELECT * FROM jsonb_to_recordset(CAST(:pins AS jsonb))
                    AS w(id text, run_id text, kind text, native_sha256 text)
            ), candidates AS MATERIALIZED (
                SELECT r.id,r.run_id,r.kind,r.created_at,r.payload,w.native_sha256
                FROM wanted w JOIN koinon_chat_tool_results r USING(id,run_id,kind)
                JOIN koinon_chat_runs u ON u.id=r.run_id AND u.tenant_id=:tenant
                JOIN koinon_chat_threads t ON t.id=u.thread_id AND t.tenant_id=:tenant
                    AND t.subject=:owner AND t.deleted_at IS NULL
            ), budget AS MATERIALIZED (
                SELECT coalesce(sum(octet_length(payload::text)),0)<=33554432 AND
                    coalesce(sum(coalesce(octet_length((payload->'asset_ids')::text),0)
                       +coalesce(octet_length(payload->>'origin_token_id'),0)+512),0)<=4194304 AS ok
                FROM candidates
            )
            , original AS MATERIALIZED (SELECT {original_comparison} AS observed)
            SELECT id,run_id,kind,created_at,CASE WHEN row_number() OVER (ORDER BY id)=1 THEN observed END
                   AS originals,payload->'asset_ids' AS assets,
                   payload::jsonb ? 'origin_token_id' AS has_origin,payload->'origin_token_id' AS origin
            FROM candidates CROSS JOIN original WHERE (SELECT ok FROM budget)
              AND {result_fields("payload::jsonb")}
              AND (NOT payload::jsonb ? 'asset_ids' OR jsonb_typeof(payload::jsonb->'asset_ids')='array')
              AND (NOT payload::jsonb ? 'source_manifest' OR
                  (jsonb_typeof(payload::jsonb->'source_manifest')='object' AND
                     (NOT (payload::jsonb->'source_manifest') ? 'sources' OR
                          payload::jsonb#>'{{source_manifest,sources}}'='[]'::jsonb OR ({qualified}))))
              AND CASE WHEN observed IS NOT NULL THEN true
                  ELSE native_sha256=public.koinon_release_native_hash('memory-pin-v1',
                        jsonb_build_array(id,id,run_id,kind,payload::text)) END
        """)
        rows = (
            await session.execute(
                statement,
                {
                    **extra_parameters,
                    "owner": owner,
                    "tenant": tenant_id,
                    "pins": json.dumps([p.model_dump(exclude={"sha256"}) for p in expected.values()]),
                },
            )
        ).mappings()
        results = {}
        originals = ()
        for row in rows:
            if row["originals"] is not None:
                originals = tuple(row["originals"])
            payload = self._recorded_result_payload(row)
            results[row["id"]] = MemoryCurrentResult(
                row["id"], row["run_id"], row["kind"], payload, row["created_at"]
            )
        if results.keys() != expected.keys():
            raise recorded_unavailable()
        if historical is not None:
            for identifier in {item["pin"] for item in originals}:
                # Apply every original token's policy to the requested catalog entry as well.
                assets = results[identifier].payload["asset_ids"]
                if requested.asset_id not in assets:
                    if len(assets) >= 500:
                        raise recorded_unavailable()
                    assets.append(requested.asset_id)
            return results, originals
        return results

    @staticmethod
    def _recorded_result_payload(row):
        identifiers = [] if row["assets"] is None else row["assets"]
        if (
            not isinstance(identifiers, list)
            or len(identifiers) > 512
            or any(not isinstance(key, str) or not 1 <= len(key) <= 64 for key in identifiers)
        ):
            raise recorded_unavailable()
        payload = {"asset_ids": identifiers}
        if row["has_origin"]:
            if row["origin"] is not None and (
                not isinstance(row["origin"], str) or not 1 <= len(row["origin"]) <= 64
            ):
                raise recorded_unavailable()
            payload["origin_token_id"] = row["origin"]
        return payload

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def recorded_current_evidence(
        self, owner, tenant_id, generations: dict, *, requested_part=None, supporting_result_ids=None
    ):
        """Read the ordinary egress result identities for selected run/generation pairs."""
        if not generations or len(generations) > 200:
            raise recorded_unavailable()
        session = self._require_session()
        if session.get_bind().dialect.name != "postgresql":
            raise recorded_unavailable()
        parameters = {"owner": owner, "tenant": tenant_id, "generations": json.dumps(generations)}
        requested_match = "true"
        occurrence_budget = "true"
        if supporting_result_ids is not None and requested_part is None:
            raise recorded_unavailable()
        if requested_part is not None:
            parameters.update(requested_parameters(requested_part, supporting_result_ids))
            requested_match = REQUESTED_PART_MATCH
            occurrence_budget = """coalesce(sum(
                CASE WHEN jsonb_typeof(payload::jsonb#>'{source_manifest,sources}')='array'
                THEN jsonb_array_length(payload::jsonb#>'{source_manifest,sources}') ELSE 0 END),0)<=500"""
        statement = text(f"""
            WITH selected AS MATERIALIZED (
                SELECT u.id, u.thread_id, u.scope, u.access_token_id, wanted.value AS generation
                FROM jsonb_each_text(CAST(:generations AS jsonb)) wanted
                JOIN koinon_chat_runs u ON u.id=wanted.key AND u.tenant_id=:tenant
                JOIN koinon_chat_threads t ON t.id=u.thread_id AND t.tenant_id=:tenant
                    AND t.subject=:owner AND t.deleted_at IS NULL
                WHERE {scope_fields("u.scope::jsonb")}
            ), candidates AS MATERIALIZED (
                SELECT u.id AS run_id, u.thread_id, u.scope, u.access_token_id,
                       r.id AS result_id, r.kind, r.payload, r.created_at
                FROM selected u JOIN koinon_chat_tool_results r ON r.run_id=u.id AND (
                    (r.kind='generation' AND r.id=u.generation) OR
                    (r.kind<>'generation' AND r.payload->>'generation_id' IS NOT DISTINCT FROM u.generation)
                )
                LIMIT 2001
            ), budget AS MATERIALIZED (
                SELECT count(*)<=2000 AND {occurrence_budget} AND bool_and({result_fields("payload::jsonb")})
                    AND coalesce(sum(octet_length(payload::text)),0)<=33554432
                    AND coalesce(sum(octet_length(scope::text)
                          +coalesce(octet_length((payload->'asset_ids')::text),0)
                          +coalesce(octet_length(payload->>'origin_token_id'),0)+512),0)<=4194304 AS ok
                FROM candidates
            )
            SELECT run_id, thread_id, scope, access_token_id, result_id, kind, created_at,
                   payload->'asset_ids' AS assets, payload->'origin_token_id' AS origin,
                   payload::jsonb ? 'origin_token_id' AS has_origin,
                   (jsonb_typeof(payload::jsonb)='object' AND
                     (NOT payload::jsonb ? 'asset_ids' OR jsonb_typeof((payload->'asset_ids')::jsonb)='array')
                     AND (NOT payload::jsonb ? 'source_manifest' OR
                       (jsonb_typeof((payload->'source_manifest')::jsonb)='object'
                         AND (NOT (payload->'source_manifest')::jsonb ? 'sources' OR
                         jsonb_typeof((payload->'source_manifest'->'sources')::jsonb)='array')))) AS valid,
                   jsonb_path_exists(payload::jsonb,
                       '$.source_manifest.sources[*] ? (@.type() != "object" ||
                            !exists(@.kind) || @.kind.type() != "string" ||
                            @.kind == "knowledge_version")') AS curated,
                   coalesce(payload::jsonb#>'{{source_manifest,sources}}','[]'::jsonb)<>'[]'::jsonb
                       AS source_bearing,
                   ({requested_match}) IS TRUE AS requested_match
            FROM candidates WHERE (SELECT ok FROM budget)
            ORDER BY run_id, result_id
        """)
        rows = (
            await session.execute(
                statement,
                parameters,
            )
        ).mappings()
        headers, results, assets = {}, {}, {}
        used_supports = set()
        for row in rows:
            run = row["run_id"]
            if requested_part is not None and row["source_bearing"]:
                used_supports.add(row["result_id"])
            if not row["valid"] or row["curated"] or not row["requested_match"]:
                # The ordinary current policy follows every curated source to its underlying roots.
                # Its body-free resolver is required before admitting these runs.
                raise recorded_unavailable()
            if run not in headers:
                scope = MemoryIntegrityScope.model_validate(row["scope"]).model_dump(
                    mode="json", exclude_none=True
                )
                headers[run] = (row["thread_id"], scope, row["access_token_id"])
                results[run] = []
                assets[run] = set(scope.get("asset_ids", []))
                assets[run].update(
                    scope[k] for k in ("workspace_id", "project_id", "collection_id") if k in scope
                )
            payload = self._recorded_result_payload(row)
            results[run].append(
                MemoryCurrentResult(row["result_id"], run, row["kind"], payload, row["created_at"])
            )
            assets[run].update(payload["asset_ids"])
        if requested_part is not None and used_supports != set(json.loads(parameters["supporting"])):
            raise recorded_unavailable()
        if headers.keys() != generations.keys() or len(set().union(*assets.values())) > 500:
            raise recorded_unavailable()
        if any(
            generation is not None
            and not any(r.kind == "generation" and r.id == generation for r in results[run])
            for run, generation in generations.items()
        ):
            raise recorded_unavailable()
        return tuple(
            MemoryCurrentEvidence(
                run, thread, owner, tenant_id, scope, token, tuple(results[run]), tuple(sorted(assets[run]))
            )
            for run, (thread, scope, token) in headers.items()
        )

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRES_NEW, read_only=True, read_from_primary=True
    )
    async def result_ids(self, run_ids):
        rows = tuple(
            (
                await self._require_session().execute(
                    select(
                        ToolResult.id,
                        ToolResult.run_id,
                        ToolResult.kind,
                        ToolResult.payload["generation_id"].as_string(),
                    )
                    .where(ToolResult.run_id.in_(run_ids))
                    .limit(2001)
                )
            ).all()
        )
        if len(rows) > 2000:
            raise AccessDenied("Select fewer conversation results", code="MEMORY_SCOPE_TOO_WIDE")
        return rows

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRES_NEW, read_only=True, read_from_primary=True
    )
    async def manifests(self, generation_ids):
        session = self._require_session()
        size = (
            select(
                func.coalesce(
                    func.sum(
                        authority_bytes(session.get_bind().dialect.name, ChatMemoryManifest.manifest_json)
                    ),
                    0,
                )
            )
            .where(ChatMemoryManifest.generation_id.in_(generation_ids))
            .scalar_subquery()
        )
        columns = tuple(
            case((size <= MAX_EGRESS_BYTES, column), else_=None).label(column.name)
            if column.name == "manifest_json"
            else column
            for column in ChatMemoryManifest.__table__.columns
        )
        rows = tuple(
            (
                await session.execute(
                    select(*columns).where(ChatMemoryManifest.generation_id.in_(generation_ids)).limit(201)
                )
            )
            .mappings()
            .all()
        )
        if len(rows) > 200 or any(row["manifest_json"] is None for row in rows):
            raise AccessDenied("Select fewer conversation generations", code="MEMORY_SCOPE_TOO_WIDE")
        return tuple(ChatMemoryManifest(**dict(row)) for row in rows)

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRES_NEW, read_only=True, read_from_primary=True
    )
    async def unbound_memory(self, subject, tenant_id, thread_id, message_ids):
        return bool(
            await self._require_session().scalar(
                select(
                    exists(
                        select(ChatMemoryManifest.id)
                        .join(ChatRun, ChatRun.id == ChatMemoryManifest.run_id)
                        .join(ChatThread, ChatThread.id == ChatRun.thread_id)
                        .where(
                            ChatThread.id == thread_id,
                            ChatThread.subject == subject,
                            ChatThread.tenant_id == tenant_id,
                            ChatRun.message_id.in_(message_ids),
                        )
                    )
                )
            )
        )

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRES_NEW, read_only=True, read_from_primary=True
    )
    async def query_results(self, tenant_id, query_id):
        # Native query UUIDs also occur in observed source manifests when a tool fails
        # after execution. Include observations and historical generations.
        matches = (
            select(ToolResult.id)
            .join(ChatRun, ChatRun.id == ToolResult.run_id)
            .where(
                ChatRun.tenant_id == tenant_id,
                or_(
                    ToolResult.payload["data"]["query_id"].as_string() == query_id,
                    cast(ToolResult.payload, Text).contains(query_id, autoescape=True),
                ),
            )
        )
        size = (
            select(func.coalesce(func.sum(payload_bytes(self._require_session().get_bind().dialect.name)), 0))
            .where(ToolResult.id.in_(matches))
            .scalar_subquery()
        )
        rows = tuple(
            (
                await self._require_session().execute(
                    select(
                        ToolResult.id,
                        ToolResult.run_id,
                        ToolResult.kind,
                        ToolResult.created_at,
                        case((size <= MAX_EGRESS_BYTES, ToolResult.payload), else_=None),
                        ChatThread.subject,
                    )
                    .join(ChatRun, ChatRun.id == ToolResult.run_id)
                    .join(ChatThread, ChatThread.id == ChatRun.thread_id)
                    .where(
                        ChatRun.tenant_id == tenant_id,
                        or_(
                            ToolResult.payload["data"]["query_id"].as_string() == query_id,
                            cast(ToolResult.payload, Text).contains(query_id, autoescape=True),
                        ),
                    )
                    .limit(201)
                )
            ).all()
        )
        if len(rows) > 200 or any(row[4] is None for row in rows):
            raise AccessDenied("This result has too many conversation origins", code="MEMORY_SCOPE_TOO_WIDE")
        return tuple((MemoryCurrentResult(row[0], row[1], row[2], row[4], row[3]), row[5]) for row in rows)

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRES_NEW, read_only=True, read_from_primary=True
    )
    async def fixed(self, subject, tenant_id, run_ids, result_ids):
        headers = tuple(
            (
                await self._require_session().execute(
                    select(ChatRun, ChatThread)
                    .join(ChatThread, ChatThread.id == ChatRun.thread_id)
                    .where(
                        ChatRun.id.in_(run_ids),
                        ChatRun.tenant_id == tenant_id,
                        ChatThread.tenant_id == tenant_id,
                        ChatThread.subject == subject,
                        ChatThread.deleted_at.is_(None),
                    )
                    .limit(201)
                )
            ).all()
        )
        size = (
            select(func.coalesce(func.sum(payload_bytes(self._require_session().get_bind().dialect.name)), 0))
            .where(ToolResult.id.in_(result_ids))
            .scalar_subquery()
        )
        results = tuple(
            (
                await self._require_session().scalars(
                    select(ToolResult)
                    .where(ToolResult.id.in_(result_ids), size <= MAX_EGRESS_BYTES)
                    .limit(2001)
                )
            ).all()
        )
        return headers, results
