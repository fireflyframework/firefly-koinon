# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bounded native primary reads for personal context and immutable manifests."""

from dataclasses import dataclass, replace

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository, transactional
from pyfly.data.transaction import Propagation
from sqlalchemy import LargeBinary, Text, and_, cast, exists, func, or_, select, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import aliased

from koinon.assistants.entities import ChatEvent, ChatMessage, ChatRun, ChatThread, ToolResult
from koinon.assistants.history.entities import ChatFolder
from koinon.assistants.memory.entities import ChatMemoryManifest
from koinon.assistants.memory.projections import MemoryCandidate as MemoryCandidate
from koinon.assistants.memory.projections import MemoryCurrentEvidence, MemoryCurrentResult
from koinon.catalog.errors import AccessDenied
from koinon.organization_chat.entities import OrganizationChatSetting

MAX_RESULT_BYTES = 3 * 1024 * 1024


@dataclass(frozen=True)
class ProposalMemoryDependency:
    run_id: str
    thread_id: str
    generation_id: str | None
    user_message_id: str
    user_sha256: str
    answer_message_id: str
    answer_sha256: str
    answer_included: bool
    scope_sha256: str
    source_manifest_sha256: str | None
    attachment_sha256: str
    origin_token_id: str | None
    result_pins: tuple


@dataclass(frozen=True)
class ProposalMemoryAuthority:
    generation_id: str
    run_id: str
    tenant_id: str
    subject: str
    thread_id: str
    mode: str
    folder_id: str | None
    folder_revision: int | None
    organization_policy_revision: int
    effective_policy: object
    knowledge_scope: dict
    asset_ids: tuple
    origin_token_id: str | None
    has_turns: bool
    historical: bool
    dependencies: tuple[ProposalMemoryDependency, ...]


def value_bytes(dialect: str, value):
    text = cast(value, Text)
    return func.octet_length(text) if dialect == "postgresql" else func.length(cast(text, LargeBinary))


def authority_bytes(dialect: str, value):
    text = cast(value, Text)
    quoted = cast(func.to_json(text), Text) if dialect == "postgresql" else func.json_quote(text)
    return value_bytes(dialect, quoted)


def payload_bytes(dialect: str):
    return authority_bytes(dialect, ToolResult.payload)


@repository(name="assistants.memory_manifests")
class ChatMemoryRepository(Repository[ChatMemoryManifest, str]):
    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def proposal_dependency_state(self, proof, values):
        """Pin authorized dependency material without retaining its protected contents."""
        from koinon.assistants.proposal_sources import check_memory_proof

        check_memory_proof(proof)
        admission = proof.admission
        owner = admission.identity.run
        if any(
            (value.subject, value.tenant_id, value.run_id) != (owner.subject, owner.tenant_id, owner.id)
            for value in values
        ):
            raise AccessDenied("Personal memory is unavailable", code="MEMORY_UNAVAILABLE")
        refs = tuple(ref for value in values for ref in value.dependencies)
        if not refs:
            return ()
        runs = {ref.run_id for ref in refs}
        messages = {identifier for ref in refs for identifier in (ref.user_message_id, ref.answer_message_id)}
        threads = {ref.thread_id for ref in refs}
        results = {pin.id for ref in refs for pin in ref.result_pins}
        generations = {ref.generation_id for ref in refs if ref.generation_id is not None}
        if len(refs) > 128 or len(results) > 1024:
            raise AccessDenied("Request a smaller conversation page", code="MEMORY_PAGE_TOO_WIDE")
        if not runs <= admission.memory_runs or not results <= admission.memory_results:
            raise AccessDenied("Personal memory is unavailable", code="MEMORY_UNAVAILABLE")

        def digest(column):
            return func.sha256(func.convert_to(cast(column, Text), "UTF8"))

        statements = (
            select(
                ChatRun.id,
                ChatRun.tenant_id,
                ChatRun.thread_id,
                ChatRun.user_message_id,
                ChatRun.message_id,
                ChatRun.access_token_id,
                ChatRun.status,
                ChatRun.attempts,
                ChatRun.sequence,
                digest(ChatRun.scope),
                digest(ChatRun.reader_source_selection),
            )
            .where(ChatRun.id.in_(runs))
            .order_by(ChatRun.id)
            .limit(129),
            select(
                ChatThread.id,
                ChatThread.tenant_id,
                ChatThread.subject,
                digest(ChatThread.scope),
            )
            .where(ChatThread.id.in_(threads))
            .order_by(ChatThread.id)
            .limit(129),
            select(
                ChatMessage.id,
                ChatMessage.thread_id,
                ChatMessage.role,
                ChatMessage.status,
                digest(ChatMessage.text),
                digest(ChatMessage.artifacts),
                digest(ChatMessage.citations),
                digest(ChatMessage.answer_policy),
                digest(ChatMessage.presentation),
            )
            .where(ChatMessage.id.in_(messages))
            .order_by(ChatMessage.id)
            .limit(257),
            select(ToolResult.id, ToolResult.run_id, ToolResult.kind, digest(ToolResult.payload))
            .where(ToolResult.id.in_(results))
            .order_by(ToolResult.id)
            .limit(1025),
            select(
                ChatMemoryManifest.id,
                ChatMemoryManifest.generation_id,
                ChatMemoryManifest.run_id,
                ChatMemoryManifest.tenant_id,
                ChatMemoryManifest.subject,
                ChatMemoryManifest.thread_id,
                ChatMemoryManifest.manifest_sha256,
                digest(ChatMemoryManifest.manifest_json),
            )
            .where(ChatMemoryManifest.generation_id.in_(generations))
            .order_by(ChatMemoryManifest.id)
            .limit(129),
        )
        # Consent to future memory use is checked by policy, not pinned as historical material.
        return tuple(
            [
                tuple(tuple(row) for row in (await self._require_session().execute(statement)).all())
                for statement in statements
            ]
        )

    @staticmethod
    def _proposal_policy(subject, tenant_id):
        from koinon.assistants.proposal_sources import identity_policy

        proof = identity_policy(subject, tenant_id)
        if proof is None:
            raise AccessDenied("Proposal authority is unavailable", code="MEMORY_UNAVAILABLE")
        return proof

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def recorded_active_inputs(self, subject, tenant_id, thread_id, run_ids):
        from koinon.assistants.memory.recorded_projection import check_active_projection
        from koinon.evidence.recorded_documents import current_recorded_invocation, recorded_unavailable

        admission = current_recorded_invocation().memory_request
        if admission is None or (subject, tenant_id) != (admission.owner, admission.tenant_id):
            raise recorded_unavailable()
        wanted = set(run_ids)
        if not any(
            proof.memory_branch == "active"
            and proof.header.thread_id == thread_id
            and proof.memory is not None
            and proof.memory.manifest is not None
            and proof.memory.manifest.has_turns
            and wanted == {dep.run_id for dep in proof.memory.dependencies}
            for proof in admission.proofs
        ):
            raise recorded_unavailable()
        session = self._require_session()
        if session.get_bind().dialect.name != "postgresql" or len(wanted) > 128:
            raise recorded_unavailable()
        summaries = (
            await session.execute(
                select(ToolResult.run_id, func.count(), func.sum(payload_bytes("postgresql")))
                .where(ToolResult.run_id.in_(wanted))
                .group_by(ToolResult.run_id)
            )
        ).all()
        if (
            any(count > 128 or size > MAX_RESULT_BYTES for _, count, size in summaries)
            or sum(row[2] for row in summaries) > 32 * 1024 * 1024
        ):
            raise recorded_unavailable()
        await check_active_projection(session, tenant_id, run_ids)
        context = await self._context_identity(subject, tenant_id, thread_id)
        candidates = {c.run_id: c for c in await self._candidate_identities(subject, tenant_id, run_ids)}
        if candidates.keys() != wanted:
            raise recorded_unavailable()
        current = {}
        for start in range(0, len(run_ids), 51):
            current.update(
                {
                    c.run_id: c
                    for c in await self._active_identity_evidence(
                        subject, tenant_id, run_ids[start : start + 51]
                    )
                }
            )
        latest = (
            self._generation_query(ChatRun.id)
            .with_only_columns(ToolResult.id)
            .correlate(ChatRun)
            .scalar_subquery()
        )
        generations = dict(
            (
                await session.execute(
                    select(ChatRun.id, latest).where(ChatRun.id.in_(wanted), ChatRun.tenant_id == tenant_id)
                )
            ).all()
        )
        if current.keys() != wanted or generations.keys() != wanted or context is None:
            raise recorded_unavailable()
        return context, candidates, current, generations

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def proposal_current_evidence(self, subject, tenant_id, run_ids):
        self._proposal_policy(subject, tenant_id)
        return await self._active_identity_evidence(subject, tenant_id, run_ids)

    async def _active_identity_evidence(self, subject, tenant_id, run_ids):
        from koinon.answers.contexts import active_result_rows

        values = await self.current_evidence(subject, tenant_id, run_ids)
        session = self._require_session()
        ids = tuple(row.id for value in values for row in value.results)
        fields = (
            ToolResult.payload["reset_sequence"].as_integer(),
            ToolResult.payload["release"]["publication_sequence"].as_integer(),
            ToolResult.payload["seal_sha256"].as_string(),
            ToolResult.payload["context_sha256"].as_string(),
            ToolResult.payload["generation"]["status"].as_string(),
        )
        metadata = {
            row[0]: row[1:]
            for row in (
                await session.execute(
                    select(ToolResult.id, *fields).where(ToolResult.id.in_(ids)).limit(1025)
                )
            ).all()
        }
        resets = dict(
            (
                await session.execute(
                    select(ChatEvent.run_id, func.max(ChatEvent.sequence))
                    .where(ChatEvent.run_id.in_(run_ids), ChatEvent.type == "message_reset")
                    .group_by(ChatEvent.run_id)
                )
            ).all()
        )
        artifacts = func.jsonb_array_elements(cast(ChatMessage.artifacts, JSONB)).table_valued(
            "value", joins_implicitly=True
        )
        associations = (
            await session.execute(
                select(ChatRun.id, cast(artifacts.c.value, JSONB)["id"].astext)
                .select_from(ChatRun)
                .join(ChatMessage, ChatMessage.id == ChatRun.message_id)
                .join(artifacts, true())
                .where(ChatRun.id.in_(run_ids), cast(artifacts.c.value, JSONB)["run_id"].astext == ChatRun.id)
                .limit(1025)
            )
        ).all()
        if len(associations) > 1024:
            raise AccessDenied("Request a smaller conversation page", code="MEMORY_PAGE_TOO_WIDE")
        output = []
        for value in values:
            rows = []
            for row in value.results:
                reset, sequence, seal, context, status = metadata[row.id]
                rows.append(
                    replace(
                        row,
                        payload={
                            **row.payload,
                            "reset_sequence": reset,
                            "release": {"publication_sequence": sequence},
                            "seal_sha256": seal,
                            "context_sha256": context,
                            "generation": {**row.payload["generation"], "status": status},
                        },
                    )
                )
            active = tuple(
                active_result_rows(
                    rows,
                    reset=resets.get(value.run_id),
                    run_id=value.run_id,
                    artifacts=[
                        {"id": item[1], "run_id": item[0]} for item in associations if item[0] == value.run_id
                    ],
                )
            )
            assets = set(value.scope.get("asset_ids", []))
            assets.update(
                value.scope[key]
                for key in ("workspace_id", "project_id", "collection_id")
                if value.scope.get(key)
            )
            assets.update(key for row in active for key in row.payload.get("asset_ids", []))
            output.append(replace(value, results=active, asset_ids=tuple(sorted(assets))))
        return tuple(output)

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def proposal_authority(self, subject, tenant_id, run_id):
        proof = self._proposal_policy(subject, tenant_id)
        if run_id != proof.identity.run.id:
            raise AccessDenied("Proposal authority is unavailable", code="MEMORY_UNAVAILABLE")
        from koinon.assistants.memory.dtos import MemoryResultPin
        from koinon.organization_chat.dtos import OrganizationMemoryPolicy

        evidence = (await self.proposal_current_evidence(subject, tenant_id, (run_id,)))[0]
        generations = [row for row in evidence.results if row.kind == "generation"]
        if not generations:
            return None, evidence
        generation = max(
            generations, key=lambda row: (row.payload["generation"]["start_sequence"], row.created_at, row.id)
        )
        data = ChatMemoryManifest.manifest_json
        fields = (
            "mode",
            "folder_revision",
            "organization_policy_revision",
            "effective_policy",
            "knowledge_scope",
            "asset_ids",
            "origin_token_id",
        )
        row = (
            await self._require_session().execute(
                select(
                    ChatMemoryManifest.generation_id,
                    ChatMemoryManifest.run_id,
                    ChatMemoryManifest.tenant_id,
                    ChatMemoryManifest.subject,
                    ChatMemoryManifest.thread_id,
                    ChatMemoryManifest.folder_id,
                    *(data[key].label(key) for key in fields),
                    func.jsonb_array_length(cast(data["turns"], JSONB)).label("turn_count"),
                ).where(ChatMemoryManifest.generation_id == generation.id)
            )
        ).first()
        if row is None:
            return None, evidence
        if (row.subject, row.tenant_id, row.run_id) != (subject, tenant_id, run_id):
            raise AccessDenied("Personal memory is unavailable", code="MEMORY_UNAVAILABLE")
        dependencies = func.jsonb_array_elements(cast(data["dependencies"], JSONB)).table_valued(
            "value", joins_implicitly=True
        )
        item = cast(dependencies.c.value, JSONB)
        keys = tuple(ProposalMemoryDependency.__dataclass_fields__)
        dependency_rows = (
            (
                await self._require_session().execute(
                    select(*(item[key].label(key) for key in keys))
                    .select_from(ChatMemoryManifest, dependencies)
                    .where(ChatMemoryManifest.generation_id == generation.id)
                    .limit(129)
                )
            )
            .mappings()
            .all()
        )
        if len(dependency_rows) > 128 or row.turn_count > 20:
            raise AccessDenied("Request a smaller conversation page", code="MEMORY_PAGE_TOO_WIDE")
        refs = tuple(
            ProposalMemoryDependency(
                **{
                    **dict(item),
                    "result_pins": tuple(
                        MemoryResultPin.model_validate(pin) for pin in item["result_pins"] or []
                    ),
                }
            )
            for item in dependency_rows
        )
        if sum(len(ref.result_pins) for ref in refs) > 1024 or any(
            len(ref.result_pins) > 128 for ref in refs
        ):
            raise AccessDenied("Request a smaller conversation page", code="MEMORY_PAGE_TOO_WIDE")
        value = ProposalMemoryAuthority(
            **{
                key: getattr(row, key)
                for key in (
                    "generation_id",
                    "run_id",
                    "tenant_id",
                    "subject",
                    "thread_id",
                    "mode",
                    "folder_id",
                    "folder_revision",
                    "organization_policy_revision",
                    "knowledge_scope",
                    "origin_token_id",
                )
            },
            effective_policy=OrganizationMemoryPolicy.model_validate(row.effective_policy),
            asset_ids=tuple(row.asset_ids),
            has_turns=bool(row.turn_count),
            dependencies=refs,
            historical=proof.identity.run.status in {"completed", "failed", "cancelled"}
            and generation.payload["generation"]["status"] != "started",
        )
        return value, evidence

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def proposal_context(self, subject, tenant_id, thread_id):
        self._proposal_policy(subject, tenant_id)
        return await self._context_identity(subject, tenant_id, thread_id)

    async def _context_identity(self, subject, tenant_id, thread_id):
        return (
            await self._require_session().execute(
                select(
                    ChatThread.id,
                    ChatThread.subject,
                    ChatThread.tenant_id,
                    ChatThread.folder_id,
                    ChatThread.deleted_at,
                    ChatThread.archived_at,
                    ChatFolder.id.label("folder_exists"),
                    ChatFolder.subject.label("folder_subject"),
                    ChatFolder.tenant_id.label("folder_tenant_id"),
                    ChatFolder.revision.label("folder_revision"),
                    ChatFolder.memory_enabled,
                    OrganizationChatSetting.memory_policy_json,
                    OrganizationChatSetting.revision.label("organization_revision"),
                )
                .outerjoin(ChatFolder, ChatFolder.id == ChatThread.folder_id)
                .outerjoin(OrganizationChatSetting, OrganizationChatSetting.tenant_id == ChatThread.tenant_id)
                .where(
                    ChatThread.id == thread_id,
                    ChatThread.subject == subject,
                    ChatThread.tenant_id == tenant_id,
                )
            )
        ).first()

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def proposal_candidates(self, subject, tenant_id, run_ids):
        self._proposal_policy(subject, tenant_id)
        return await self._candidate_identities(subject, tenant_id, run_ids)

    async def _candidate_identities(self, subject, tenant_id, run_ids):
        statement = self._candidates(subject, tenant_id)
        columns = tuple(statement.selected_columns)

        def sha(value):
            return func.encode(func.sha256(func.convert_to(value, "UTF8")), "hex")

        return tuple(
            (
                await self._require_session().execute(
                    statement.with_only_columns(
                        columns[0].label("run_id"),
                        columns[1].label("thread_id"),
                        columns[2],
                        columns[3],
                        columns[5].label("user_message_id"),
                        sha(columns[6]).label("user_sha256"),
                        columns[7].label("answer_message_id"),
                        sha(columns[8]).label("answer_sha256"),
                        columns[10].label("private_thread"),
                        maintain_column_froms=True,
                    )
                    .where(ChatRun.id.in_(run_ids))
                    .limit(129)
                )
            ).all()
        )

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def proposal_pinned_results(self, subject, tenant_id, identifiers):
        self._proposal_policy(subject, tenant_id)
        if len(identifiers) > 1024:
            raise AccessDenied("Request a smaller conversation page", code="MEMORY_PAGE_TOO_WIDE")
        rows = (
            await self._require_session().execute(
                select(
                    ToolResult.id,
                    ToolResult.run_id,
                    ToolResult.kind,
                    ToolResult.created_at,
                    ToolResult.payload["asset_ids"],
                    ToolResult.payload["origin_token_id"].as_string(),
                )
                .where(ToolResult.id.in_(identifiers))
                .limit(1025)
            )
        ).all()
        return tuple(
            MemoryCurrentResult(
                row[0], row[1], row[2], {"asset_ids": row[4] or [], "origin_token_id": row[5]}, row[3]
            )
            for row in rows
        )

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def result_context(self, subject, tenant_id, run_id, result_id):
        return (
            await self._require_session().execute(
                select(ChatRun.scope, ChatRun.access_token_id, ChatThread.id, ToolResult)
                .join(ChatThread, ChatThread.id == ChatRun.thread_id)
                .join(ToolResult, ToolResult.run_id == ChatRun.id)
                .where(
                    ChatRun.id == run_id,
                    ToolResult.id == result_id,
                    ChatRun.tenant_id == tenant_id,
                    ChatThread.tenant_id == tenant_id,
                    ChatThread.subject == subject,
                    ChatThread.deleted_at.is_(None),
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def current_evidence(self, subject: str, tenant_id: str, run_ids: tuple[str, ...]):
        session = self._require_session()
        headers = (
            await session.execute(
                select(ChatRun.id, ChatRun.thread_id, ChatRun.scope, ChatRun.access_token_id)
                .join(ChatThread, ChatThread.id == ChatRun.thread_id)
                .where(
                    ChatRun.id.in_(run_ids),
                    ChatRun.tenant_id == tenant_id,
                    ChatThread.tenant_id == tenant_id,
                    ChatThread.subject == subject,
                    ChatThread.deleted_at.is_(None),
                )
                .limit(52)
            )
        ).all()
        if {item[0] for item in headers} != set(run_ids):
            raise AccessDenied("Conversation is unavailable", code="MEMORY_UNAVAILABLE")
        rows = (
            await session.execute(
                select(
                    ToolResult.id,
                    ToolResult.run_id,
                    ToolResult.kind,
                    ToolResult.created_at,
                    ToolResult.payload["asset_ids"],
                    ToolResult.payload["origin_token_id"].as_string(),
                    ToolResult.payload["generation_id"].as_string(),
                    ToolResult.payload["generation"]["start_sequence"].as_integer(),
                )
                .where(ToolResult.run_id.in_(run_ids))
                .limit(1025)
            )
        ).all()
        if len(rows) > 1024:
            raise AccessDenied("Request a smaller conversation page", code="MEMORY_PAGE_TOO_WIDE")
        results = tuple(
            MemoryCurrentResult(
                item[0],
                item[1],
                item[2],
                {
                    "asset_ids": item[4] or [],
                    "origin_token_id": item[5],
                    "generation_id": item[6],
                    "generation": {"start_sequence": item[7]},
                },
                item[3],
            )
            for item in rows
        )
        output = []
        for run_id, thread_id, scope, token in headers:
            assets = set(scope.get("asset_ids", []))
            assets.update(
                scope[key] for key in ("workspace_id", "project_id", "collection_id") if scope.get(key)
            )
            own = tuple(item for item in results if item.run_id == run_id)
            assets.update(key for item in own for key in item.payload["asset_ids"])
            if len(assets) > 512:
                raise AccessDenied("Request a smaller conversation page", code="MEMORY_PAGE_TOO_WIDE")
            output.append(
                MemoryCurrentEvidence(
                    run_id, thread_id, subject, tenant_id, scope, token, own, tuple(sorted(assets))
                )
            )
        return tuple(output)

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def result_window(self, run_id: str):
        session = self._require_session()
        count, size = (
            await session.execute(
                select(
                    func.count(), func.coalesce(func.sum(payload_bytes(session.get_bind().dialect.name)), 0)
                ).where(ToolResult.run_id == run_id)
            )
        ).one()
        if count > 128 or size > MAX_RESULT_BYTES:
            return None
        count_query = select(func.count()).where(ToolResult.run_id == run_id).scalar_subquery()
        size_query = (
            select(func.coalesce(func.sum(payload_bytes(session.get_bind().dialect.name)), 0))
            .where(ToolResult.run_id == run_id)
            .scalar_subquery()
        )
        rows = tuple(
            (
                await session.scalars(
                    select(ToolResult)
                    .where(ToolResult.run_id == run_id, count_query <= 128, size_query <= MAX_RESULT_BYTES)
                    .limit(129)
                )
            ).all()
        )
        return rows if len(rows) == count else None

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def pins_fit(self, identifiers: tuple[str, ...], *, message_ids: tuple[str, ...] = ()) -> bool:
        if len(identifiers) > 1024 or len(message_ids) > 256:
            return False
        session = self._require_session()
        count, size = (
            await session.execute(
                select(
                    func.count(), func.coalesce(func.sum(payload_bytes(session.get_bind().dialect.name)), 0)
                ).where(ToolResult.id.in_(identifiers))
            )
        ).one()
        message_count, message_size = (
            await session.execute(
                select(
                    func.count(),
                    func.coalesce(
                        func.sum(authority_bytes(session.get_bind().dialect.name, ChatMessage.text)), 0
                    ),
                ).where(ChatMessage.id.in_(message_ids))
            )
        ).one()
        return (
            count == len(identifiers)
            and message_count == len(message_ids)
            and size + message_size <= MAX_RESULT_BYTES
        )

    def _candidates(self, subject: str, tenant_id: str):
        user, answer, old = aliased(ChatMessage), aliased(ChatMessage), aliased(ChatRun)
        private = exists(
            select(ToolResult.id)
            .join(old, old.id == ToolResult.run_id)
            .where(old.thread_id == ChatThread.id, ToolResult.kind == "attachment")
        )
        return (
            select(
                ChatRun.id,
                ChatThread.id,
                ChatThread.folder_id,
                ChatRun.scope,
                ChatRun.created_at,
                user.id,
                user.text,
                answer.id,
                answer.text,
                answer.answer_policy,
                private,
                ChatThread.title,
                user.created_at,
            )
            .join(ChatThread, ChatThread.id == ChatRun.thread_id)
            .join(user, user.id == ChatRun.user_message_id)
            .join(answer, answer.id == ChatRun.message_id)
            .where(
                ChatRun.tenant_id == tenant_id,
                ChatThread.tenant_id == tenant_id,
                ChatThread.subject == subject,
                ChatThread.deleted_at.is_(None),
                ChatThread.archived_at.is_(None),
                ChatRun.status == "completed",
                user.status == "completed",
                answer.status == "completed",
                user.thread_id == ChatThread.id,
                answer.thread_id == ChatThread.id,
                user.role == "user",
                answer.role == "assistant",
            )
        )

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def candidates(
        self,
        subject,
        tenant_id,
        run,
        *,
        folder_id,
        project_enabled,
        limit,
        identities_only=False,
        allowed_run_ids=None,
    ):
        statement = self._candidates(subject, tenant_id).where(ChatRun.created_at < run.created_at)
        statement = statement.where(
            or_(
                ChatThread.id == run.thread_id,
                and_(
                    ChatThread.folder_id == folder_id,
                    ChatThread.id != run.thread_id,
                ),
            )
            if project_enabled
            else ChatThread.id == run.thread_id
        )
        if allowed_run_ids is not None:
            statement = statement.where(ChatRun.id.in_(allowed_run_ids))
        if identities_only:
            statement = statement.with_only_columns(ChatRun.id, maintain_column_froms=True)
        rows = (
            await self._require_session().execute(
                statement.order_by(
                    (ChatThread.id == run.thread_id).desc(), ChatRun.created_at.desc(), ChatRun.id.desc()
                ).limit(min(80, limit))
            )
        ).all()
        return (
            tuple(row[0] for row in rows) if identities_only else tuple(MemoryCandidate(*row) for row in rows)
        )

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def selected(self, subject, tenant_id, run_ids: tuple[str, ...]):
        rows = (
            await self._require_session().execute(
                self._candidates(subject, tenant_id).where(ChatRun.id.in_(run_ids)).limit(129)
            )
        ).all()
        return tuple(MemoryCandidate(*row) for row in rows)

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def for_generation(self, generation_id: str):
        return await self._require_session().scalar(
            select(ChatMemoryManifest).where(ChatMemoryManifest.generation_id == generation_id)
        )

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def generation(self, run_id: str):
        return await self._require_session().scalar(self._generation_query(run_id))

    @staticmethod
    def _generation_query(run_id):
        reset = (
            select(func.max(ChatEvent.sequence))
            .where(
                ChatEvent.run_id == run_id,
                ChatEvent.type == "message_reset",
            )
            .correlate(ChatRun)
            .scalar_subquery()
        )
        return (
            select(ToolResult)
            .where(
                ToolResult.run_id == run_id,
                ToolResult.kind == "generation",
                or_(
                    reset.is_(None), ToolResult.payload["generation"]["start_sequence"].as_integer() >= reset
                ),
            )
            .order_by(
                ToolResult.payload["generation"]["start_sequence"].as_integer().desc(),
                ToolResult.created_at.desc(),
                ToolResult.id.desc(),
            )
            .limit(1)
        )

    @transactional(datasource="primary", propagation=Propagation.REQUIRES_NEW)
    async def insert_manifest(self, value: ChatMemoryManifest):
        self._require_session().add(value)
        await self._require_session().flush()

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def context(self, subject: str, tenant_id: str, thread_id: str):
        return (
            await self._require_session().execute(
                select(ChatThread, ChatFolder, OrganizationChatSetting)
                .outerjoin(ChatFolder, ChatFolder.id == ChatThread.folder_id)
                .outerjoin(OrganizationChatSetting, OrganizationChatSetting.tenant_id == ChatThread.tenant_id)
                .where(
                    ChatThread.id == thread_id,
                    ChatThread.tenant_id == tenant_id,
                    ChatThread.subject == subject,
                )
            )
        ).one_or_none()

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def active_manifests(self, subject: str, tenant_id: str, run_ids: tuple[str, ...]):
        reset = (
            select(ChatEvent.run_id.label("run_id"), func.max(ChatEvent.sequence).label("sequence"))
            .where(ChatEvent.run_id.in_(run_ids), ChatEvent.type == "message_reset")
            .group_by(ChatEvent.run_id)
            .cte("memory_reset")
        )
        latest = (
            select(
                ToolResult.id.label("id"),
                ToolResult.run_id.label("run_id"),
                func.row_number()
                .over(
                    partition_by=ToolResult.run_id,
                    order_by=(
                        ToolResult.payload["generation"]["start_sequence"].as_integer().desc(),
                        ToolResult.created_at.desc(),
                        ToolResult.id.desc(),
                    ),
                )
                .label("position"),
            )
            .outerjoin(reset, reset.c.run_id == ToolResult.run_id)
            .where(
                ToolResult.run_id.in_(run_ids),
                ToolResult.kind == "generation",
                or_(
                    reset.c.sequence.is_(None),
                    ToolResult.payload["generation"]["start_sequence"].as_integer() >= reset.c.sequence,
                ),
            )
            .cte("memory_latest")
        )
        return tuple(
            (
                await self._require_session().execute(
                    select(ChatRun.id, ChatRun.status, ToolResult, ChatMemoryManifest)
                    .join(ChatThread, ChatThread.id == ChatRun.thread_id)
                    .outerjoin(latest, and_(latest.c.run_id == ChatRun.id, latest.c.position == 1))
                    .outerjoin(ToolResult, ToolResult.id == latest.c.id)
                    .outerjoin(ChatMemoryManifest, ChatMemoryManifest.generation_id == ToolResult.id)
                    .where(
                        ChatRun.id.in_(run_ids),
                        ChatRun.tenant_id == tenant_id,
                        ChatThread.tenant_id == tenant_id,
                        ChatThread.subject == subject,
                        ChatThread.deleted_at.is_(None),
                    )
                    .limit(52)
                )
            ).all()
        )

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def pinned_results(self, identifiers: tuple[str, ...]):
        session = self._require_session()
        size = (
            select(func.coalesce(func.sum(payload_bytes(session.get_bind().dialect.name)), 0))
            .where(ToolResult.id.in_(identifiers))
            .scalar_subquery()
        )
        return tuple(
            (
                await session.scalars(
                    select(ToolResult)
                    .where(ToolResult.id.in_(identifiers), size <= MAX_RESULT_BYTES)
                    .limit(1025)
                )
            ).all()
        )

    @transactional(
        datasource="primary", propagation=Propagation.REQUIRED, read_only=True, read_from_primary=True
    )
    async def availability(self, references, *, folder_id):
        identifiers = tuple(sorted({item.thread_id for item in references}))
        return tuple(
            (
                await self._require_session().execute(
                    select(ChatThread, ChatFolder)
                    .outerjoin(ChatFolder, ChatFolder.id == ChatThread.folder_id)
                    .where(ChatThread.id.in_(identifiers))
                    .limit(513)
                )
            ).all()
        )
