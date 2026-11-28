# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from contextlib import asynccontextmanager, suppress
from datetime import timedelta

from pyfly.container import Provider, service
from pyfly.data.relational.sqlalchemy import LockMode, transactional
from pyfly.kernel import ConflictException, InvalidRequestException
from sqlalchemy import JSON, and_, cast, func, or_, select, update
from sqlalchemy.exc import DBAPIError

from koinon.answers.release_proofs import AnswerReleaseProofPublisher, current_publication
from koinon.assistants.entities import ChatRun
from koinon.assistants.lifecycle import timestamp
from koinon.assistants.product_context import AssistantProductContext
from koinon.assistants.run_sources import queue_source_unit
from koinon.assistants.service import AssistantService
from koinon.knowledge.capture_dtos import CapturedEvidence


class AssistantQueueBusy(Exception):
    """A queue transaction rolled back because a database lock was unavailable."""


@asynccontextmanager
async def _translate_queue_contention():
    try:
        yield
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) != "55P03":
            raise
        raise AssistantQueueBusy("The conversation queue is busy") from error


@service(name="assistants.queue")
class AssistantQueue:
    def __init__(
        self,
        assistants: AssistantService,
        product_context: Provider[AssistantProductContext | None] | None = None,
        release_proofs: Provider[AnswerReleaseProofPublisher | None] | None = None,
    ):
        self.assistants = assistants
        self.product_context = product_context
        self.release_proofs = release_proofs

    def proof_publisher(self):
        return self.release_proofs.get() if self.release_proofs is not None else None

    @_translate_queue_contention()
    @transactional
    async def claim(self, worker_id: str) -> ChatRun | None:
        if not worker_id or len(worker_id) > 64:
            raise InvalidRequestException("A worker identity is required", code="INVALID_WORKER")
        service = self.assistants
        session = service.runs._require_session()
        now = timestamp()
        expired = and_(ChatRun.status == "running", ChatRun.lease_until < now)
        run = await session.scalar(
            select(ChatRun)
            .where(
                or_(
                    and_(ChatRun.status == "queued", ChatRun.available_at <= now),
                    expired,
                )
            )
            .order_by(ChatRun.created_at, ChatRun.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if run is None:
            return None
        if run.attempts >= 2:
            run.status, run.error_code = "failed", "WORKER_LEASE_EXPIRED"
            run.lease_until, run.worker_id = None, None
            from koinon.assistants.entities import ChatMessage

            await session.execute(
                update(ChatMessage).where(ChatMessage.id == run.message_id).values(status="failed")
            )
            await service.record_event(
                run,
                "failed",
                {
                    "status": "failed",
                    "code": run.error_code,
                    "message": "The worker stopped before completing this answer. Try again.",
                },
            )
            return None
        run.status, run.worker_id = "running", worker_id
        run.attempts += 1
        run.lease_until = now + timedelta(seconds=service.settings.lease_seconds)
        from koinon.assistants.entities import ChatMessage

        message_values: dict[str, object] = {"status": "running"}
        if run.attempts > 1:
            message_values.update(text="", citations=[], artifacts=[], answer_policy={})
            await service.record_event(
                run, "message_reset", {"message_id": run.message_id, "status": "running"}
            )
        await session.execute(
            update(ChatMessage).where(ChatMessage.id == run.message_id).values(**message_values)
        )
        await service.record_event(
            run, "tool_activity", {"stage": "starting", "message": "Preparing your answer"}
        )
        return run

    async def locked(self, run_id: str, worker_id: str, *, read_only=False) -> ChatRun:
        run = await self.assistants.runs.find_by_id(
            run_id, **({} if read_only else {"lock": LockMode.PESSIMISTIC_WRITE})
        )
        return self._require_lease(run, worker_id)

    @staticmethod
    def _require_lease(run: ChatRun | None, worker_id: str) -> ChatRun:
        if (
            run is None
            or run.status != "running"
            or run.worker_id != worker_id
            or run.lease_until is None
            or run.lease_until <= timestamp()
        ):
            raise ConflictException("Worker no longer owns this answer", code="RUN_LEASE_LOST")
        return run

    @transactional
    async def begin_generation(
        self,
        run_id,
        worker_id,
        *,
        model_id,
        model_class,
        api,
        binding_output_mode=None,
        model_options_sha256=None,
    ):
        from koinon.assistants.audit_dtos import GenerationReceipt
        from koinon.assistants.entities import ToolResult
        from koinon.assistants.lifecycle import identifier

        run = await self.locked(run_id, worker_id)
        agent = await self.assistants.scoped(self.assistants.agents, run.tenant_id, run.agent_id)
        provider = await self.assistants.scoped(self.assistants.providers, run.tenant_id, agent.provider_id)
        if agent.revision != run.agent_revision or provider.revision != run.provider_revision:
            raise ConflictException("Agent configuration changed", code="CONFIGURATION_CHANGED")
        value = GenerationReceipt(
            id=identifier(),
            start_sequence=run.sequence,
            agent_id=agent.id,
            agent_revision=run.agent_revision,
            provider_id=provider.id,
            provider_revision=run.provider_revision,
            provider_kind=provider.kind,
            model_id=model_id,
            model_class=model_class,
            api=api,
            binding_output_mode=binding_output_mode,
            model_options_sha256=model_options_sha256,
            started_at=timestamp(),
        )
        await self.assistants.results.save(
            ToolResult(
                id=value.id,
                run_id=run.id,
                kind="generation",
                payload={
                    "generation": value.model_dump(mode="json"),
                    "origin_token_id": run.access_token_id,
                    "worker_id": worker_id,
                    "attempt": run.attempts,
                },
            )
        )
        # The receipt INSERT may have waited at the audit fence with the run row locked.
        self._require_lease(run, worker_id)
        return value.id

    @transactional
    async def heartbeat(self, run_id: str, worker_id: str) -> None:
        run = await self.locked(run_id, worker_id)
        run.lease_until = timestamp() + timedelta(seconds=self.assistants.settings.lease_seconds)
        await self.assistants.runs.save(run)

    @transactional
    async def append(self, run_id: str, worker_id: str, event_type: str, data: dict):
        run = await self.locked(run_id, worker_id)
        if event_type not in {"message_delta", "tool_activity", "openui_delta", "citation"}:
            raise InvalidRequestException("Unsupported generation event", code="INVALID_EVENT")
        if event_type == "message_delta":
            message = await self.assistants.message_repository.find_by_id(run.message_id)
            text = data.get("text")
            if not isinstance(text, str) or len(message.text) + len(text) > 256000:
                raise InvalidRequestException("Answer exceeds the supported size", code="ANSWER_TOO_LARGE")
            message.text += text
            await self.assistants.message_repository.save(message)
        return await self.assistants.record_event(run, event_type, data)

    @transactional
    async def tool_activity(self, run_id: str, worker_id: str, attempt: int, activity):
        from koinon.assistants.tool_activity import ToolActivity

        value = ToolActivity.model_validate(activity).model_dump(exclude_none=True)
        run = await self.assistants.runs.find_by_id(run_id, lock=LockMode.PESSIMISTIC_WRITE)
        cancelled = value["status"] == "cancelled" and run is not None and run.status == "cancelled"
        if (
            run is None
            or run.attempts != attempt
            or (
                not cancelled
                and (
                    run.worker_id != worker_id
                    or run.status != "running"
                    or run.lease_until is None
                    or run.lease_until <= timestamp()
                )
            )
        ):
            raise ConflictException("Worker no longer owns this tool invocation", code="RUN_LEASE_LOST")
        if value.get("result_id"):
            from koinon.assistants.entities import ToolResult

            result_run = await self.assistants.runs._require_session().scalar(
                select(ToolResult.run_id).where(ToolResult.id == value["result_id"])
            )
            if result_run != run_id:
                raise InvalidRequestException("Tool result is outside this answer", code="EVIDENCE_DENIED")
        return await self.assistants.record_event(run, "tool_activity", {"tool_activity": value})

    @_translate_queue_contention()
    async def provenance_failure(self, run_id, worker_id, code):
        run = await self.assistants.runs.find_by_id(run_id)
        from koinon.answers.dtos import EvidenceAnswerPlan
        from koinon.assistants.entities import ChatMessage
        from koinon.catalog.errors import AccessDenied
        from koinon.security.authority import primary_authority

        async with primary_authority():
            preferences = (
                await self.assistants.runs._require_session().scalar(
                    select(ChatMessage.presentation).where(ChatMessage.id == run.message_id)
                )
                or {}
            )
        from koinon.answers.language import effective_language

        language = effective_language(preferences)
        with suppress(AccessDenied):
            await self.release_answer(
                run_id,
                worker_id,
                EvidenceAnswerPlan(outcome="insufficient_evidence"),
                language,
                refusal_code=code,
            )
        await self.finish(run_id, worker_id, code=code)

    @_translate_queue_contention()
    @transactional
    async def finish(self, run_id: str, worker_id: str, *, code: str | None = None):
        from koinon.assistants.entities import ToolResult

        run = await self.locked(run_id, worker_id)
        session = self.assistants.runs._require_session()
        generations = (
            await session.execute(
                select(
                    ToolResult.id, ToolResult.created_at, ToolResult.payload["generation"].label("generation")
                ).where(
                    ToolResult.run_id == run_id,
                    ToolResult.kind == "generation",
                    ToolResult.payload["worker_id"].as_string() == worker_id,
                )
            )
        ).all()
        result = (
            max(generations, key=lambda row: (row.generation["start_sequence"], row.created_at))
            if generations
            else None
        )
        if result is not None and result.generation.get("finished_at") is None:
            value = dict(result.generation)
            value.update(finished_at=timestamp().isoformat(), status="failed" if code else "completed")
            await session.execute(
                update(ToolResult)
                .where(ToolResult.id == result.id)
                .values(
                    payload={
                        "generation": value,
                        "origin_token_id": run.access_token_id,
                        "worker_id": worker_id,
                        "attempt": run.attempts,
                    }
                )
            )
        run.status, run.error_code = ("failed", code) if code else ("completed", None)
        run.worker_id, run.lease_until = None, None
        from koinon.assistants.entities import ChatMessage

        await self.assistants.runs._require_session().execute(
            update(ChatMessage).where(ChatMessage.id == run.message_id).values(status=run.status)
        )
        await self.assistants.record_event(
            run,
            "failed" if code else "completed",
            {
                "status": run.status,
                "code": code,
                "message": "The answer could not be completed. Check the agent settings and try again."
                if code
                else "Answer complete",
            },
        )

    async def capture_manifest(self, run, kind, data, assets, capture):
        import json
        from contextlib import nullcontext

        from pyfly.kernel import ServiceUnavailableException
        from pyfly.security.context import SecurityContext
        from pyfly.security.context_holder import SecurityContextHolder

        from koinon.evidence.dtos import SourceReference

        def invalid():
            return InvalidRequestException(
                "Native source capture does not match this evidence", code="EVIDENCE_CAPTURE_INVALID"
            )

        if (
            not isinstance(capture, CapturedEvidence)
            or kind not in {"search", "query", "schema"}
            or type(capture.complete) is not bool
        ):
            raise invalid()

        if not capture.complete:
            raise ServiceUnavailableException(
                "Exact source provenance is required before using this evidence",
                code="EVIDENCE_PROVENANCE_REQUIRED",
            )

        def canonical(value):
            return json.dumps(
                value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )

        try:
            if canonical(capture.data) != canonical(data):
                raise invalid()
            sources = tuple(
                SourceReference.model_validate(value.model_dump(mode="json")) for value in capture.sources
            )
            observed = {read.entity_id for read in capture.native_reads}
        except (AttributeError, TypeError, ValueError) as error:
            raise invalid() from error
        ids = {value.id for value in sources}
        covered = {value.asset_id for value in sources}
        if (
            len(sources) > 500
            or len(ids) != len(sources)
            or covered - set(assets)
            or (
                capture.complete
                and (
                    covered | observed != set(assets) or any(value.used_revision is None for value in sources)
                )
            )
        ):
            raise invalid()
        thread = await self.assistants.threads.find_by_id(run.thread_id)
        context = nullcontext()
        if run.access_token_id:
            if self.assistants.catalog.restriction is None:
                raise ServiceUnavailableException(
                    "Originating authority is unavailable", code="TOKEN_AUTHORITY_UNAVAILABLE"
                )
            issuer, _, sub = thread.subject.partition("|")
            context = SecurityContextHolder.using(
                SecurityContext(
                    user_id=sub,
                    attributes={"iss": issuer, "sub": sub, "koinon_token_id": run.access_token_id},
                )
            )
        with context:
            await self.assistants.validate_scope(thread.subject, run.tenant_id, run.scope)
            for offset in range(0, len(assets), 128):
                await self.assistants.validate_scope(
                    thread.subject, run.tenant_id, {"asset_ids": assets[offset : offset + 128]}, run.scope
                )
            admitted = {}
            for asset_id in assets:
                entry = await self.assistants.catalog.get(thread.subject, run.tenant_id, asset_id)
                if entry.kind not in ({"document", "knowledge_item"} if kind == "search" else {"dataset"}):
                    raise invalid()
                await self.assistants.catalog.authorize(
                    thread.subject,
                    run.tenant_id,
                    "knowledge:search"
                    if kind == "search"
                    else "query:execute"
                    if kind == "query"
                    else "catalog:read",
                    entry.workspace_id,
                )
                admitted[asset_id] = entry
            for source in sources:
                entry = admitted[source.asset_id]
                if (
                    "knowledge_item" if source.kind == "knowledge_version" else source.kind
                ) != entry.kind or (source.source_id is not None and source.source_id != entry.parent_id):
                    raise invalid()
        return {
            "version": 1,
            "complete": capture.complete,
            "sources": [value.model_dump(mode="json") for value in sources],
        }

    async def native_receipts(self, run, assets, capture, result_id, generation_id, *, authorized=True):
        values = {}
        from dataclasses import asdict

        from koinon.assistants.audit_dtos import NativeReadReceipt, RlmToolReceipt, SqlAttemptReceipt

        try:
            reads = [
                NativeReadReceipt(result_id=result_id, generation_id=generation_id, **asdict(row))
                for row in capture.native_reads
            ]
            attempts = [
                SqlAttemptReceipt(result_id=result_id, generation_id=generation_id, **asdict(row))
                for row in capture.sql_attempts
            ]
            tools = [
                RlmToolReceipt(
                    result_id=result_id, generation_id=generation_id, **row.model_dump(mode="json")
                )
                for row in capture.rlm_tools or ()
            ]
            if (
                len(reads) > 512
                or len(attempts) > 128
                or len(tools) > 256
                or any(row.tenant_id != run.tenant_id for row in tools)
                or any(row.tenant_id != run.tenant_id for row in reads)
                or len({row.ordinal for row in attempts}) != len(attempts)
            ):
                raise ValueError("Invalid native receipt scope")
            from koinon.evidence.rlm_scope import require_observed_rlm_scope

            for row in tools:
                require_observed_rlm_scope(
                    row.source_ids,
                    row.knowledge_item_ids,
                    document_sources={
                        source for read in reads if read.domain == "documents" for source in read.source_ids
                    },
                    knowledge_items={
                        read.knowledge_item_id
                        for read in reads
                        if read.domain == "knowledge" and read.knowledge_item_id is not None
                    },
                )
            thread = await self.assistants.threads.find_by_id(run.thread_id) if authorized else None
            if authorized and thread is None:
                raise ValueError("Native receipt conversation is unavailable")
            entries = {}
            for read in reads:
                if read.entity_id not in entries:
                    entries[read.entity_id] = (
                        await self.assistants.catalog.get(thread.subject, run.tenant_id, read.entity_id)
                        if thread is not None
                        else await self.forensic_entry(read.entity_id)
                    )
                entry = entries[read.entity_id]
                if (
                    entry is None
                    or entry.tenant_id != run.tenant_id
                    or entry.workspace_id != read.workspace_id
                    or read.entity_id not in assets
                ):
                    raise ValueError("Invalid native receipt resource")
            values["native_reads"] = [row.model_dump(mode="json", by_alias=True) for row in reads]
            values["sql_attempts"] = [row.model_dump(mode="json", by_alias=True) for row in attempts]
            if capture.rlm_tools is not None:
                values["rlm_tools"] = [row.model_dump(mode="json") for row in tools]
            if not authorized:
                from koinon.assistants.observation import native_receipts

                values = native_receipts(reads, attempts, tools, include_tools=capture.rlm_tools is not None)
        except (TypeError, ValueError) as error:
            raise InvalidRequestException(
                "Native read receipt is invalid", code="EVIDENCE_CAPTURE_INVALID"
            ) from error
        return values

    async def forensic_entry(self, asset_id):
        from koinon.catalog.entities import CatalogEntry

        return (
            await self.assistants.runs._require_session().execute(
                select(
                    CatalogEntry.id,
                    CatalogEntry.tenant_id,
                    CatalogEntry.kind,
                    CatalogEntry.workspace_id,
                    CatalogEntry.project_id,
                ).where(CatalogEntry.id == asset_id)
            )
        ).first()

    async def forensic_budget(self, run_id, generation_id, payload):
        from pyfly.kernel import ServiceUnavailableException

        from koinon.assistants.entities import ToolResult

        session = self.assistants.runs._require_session()
        filters = [ToolResult.run_id == run_id]
        if generation_id is not None:
            filters.append(ToolResult.payload["generation_id"].as_string() == generation_id)
        for key in ("native_reads", "sql_attempts", "rlm_tools"):
            count = await session.scalar(
                select(func.coalesce(func.sum(func.json_array_length(ToolResult.payload[key])), 0)).where(
                    *filters
                )
            )
            if count + len(payload.get(key, ())) > 1000:
                raise ServiceUnavailableException(
                    "Source audit budget exceeded", code="EVIDENCE_BUDGET_EXCEEDED"
                )
        array = ToolResult.payload["source_manifest"]["sources"]
        elements = (
            func.json_array_elements(array)
            if session.bind.dialect.name == "postgresql"
            else func.json_each(array)
        ).table_valued("value", joins_implicitly=True)
        source_id = (
            cast(elements.c.value, JSON)["id"].as_string()
            if session.bind.dialect.name == "postgresql"
            else func.json_extract(elements.c.value, "$.id")
        )
        identifiers = set(
            await session.scalars(
                select(source_id).select_from(ToolResult, elements).where(*filters).distinct().limit(501)
            )
        )
        identifiers.update(source["id"] for source in payload["source_manifest"]["sources"])
        if len(identifiers) > 500:
            raise ServiceUnavailableException("Source audit budget exceeded", code="EVIDENCE_BUDGET_EXCEEDED")

    @queue_source_unit
    @transactional(read_only=True, read_from_primary=True)
    async def capture_limits(self, run_id, worker_id, kind):
        from pyfly.kernel import ServiceUnavailableException

        from koinon.knowledge.capture_dtos import NativeCaptureLimits

        run = await self.locked(run_id, worker_id, read_only=True)
        await self.authorize_consumption(run, worker_id)
        rows = await self.assistants.active_results(run)
        reads = 1000 - sum(len(row.payload.get("native_reads", [])) for row in rows)
        attempts = 1000 - sum(len(row.payload.get("sql_attempts", [])) for row in rows)
        tools = 1000 - sum(len(row.payload.get("rlm_tools") or []) for row in rows)
        sources = {
            value["id"] for row in rows for value in row.payload.get("source_manifest", {}).get("sources", [])
        }
        if reads <= 0 or len(sources) >= 500 or kind == "query" and attempts <= 0:
            raise ServiceUnavailableException(
                "This answer reached its source audit budget. Narrow the question.",
                code="EVIDENCE_BUDGET_EXCEEDED",
            )
        return NativeCaptureLimits(
            reads=min(512, reads),
            attempts=min(128, max(0, attempts)),
            sources=500 - len(sources),
            receipt_bytes=524288,
            ids_per_read=500,
            tools=min(256, max(0, tools)),
        )

    async def check_audit_budget(self, run, payload):
        from pyfly.kernel import ServiceUnavailableException

        rows = await self.assistants.active_results(run)
        values = [row.payload for row in rows] + [payload]
        sources = {
            row["id"] for value in values for row in value.get("source_manifest", {}).get("sources", [])
        }
        if (
            sum(len(row.get("native_reads", [])) for row in values) > 1000
            or sum(len(row.get("sql_attempts", [])) for row in values) > 1000
            or sum(len(row.get("rlm_tools") or []) for row in values) > 1000
            or len(sources) > 500
        ):
            raise ServiceUnavailableException(
                "This answer reached its source audit budget. Narrow the question.",
                code="EVIDENCE_BUDGET_EXCEEDED",
            )

    @transactional
    async def observation(
        self, run_id, worker_id, kind, assets, *, capture, generation_id=None, attempt=None
    ):
        import json

        from koinon.assistants.entities import ToolResult
        from koinon.assistants.lifecycle import identifier
        from koinon.assistants.observation import source_identity
        from koinon.assistants.run_sources import _capture_digest
        from koinon.evidence.dtos import SourceReference

        run = await self.assistants.runs.find_by_id(run_id, lock=LockMode.PESSIMISTIC_WRITE)
        if run is None:
            raise ConflictException("Worker no longer owns this observation", code="RUN_LEASE_LOST")
        if run.status == "cancelled":
            if generation_id is None or type(attempt) is not int or attempt != run.attempts:
                raise ConflictException("Observation producer changed", code="RUN_LEASE_LOST")
        else:
            await self.locked(run_id, worker_id)
        session = self.assistants.runs._require_session()
        generations = (
            await session.execute(
                select(
                    ToolResult.id,
                    ToolResult.created_at,
                    ToolResult.payload["generation"].label("generation"),
                    ToolResult.payload["attempt"].as_integer().label("attempt"),
                ).where(
                    ToolResult.run_id == run_id,
                    ToolResult.kind == "generation",
                    ToolResult.payload["worker_id"].as_string() == worker_id,
                )
            )
        ).all()
        if generation_id is not None:
            producer = next((row for row in generations if row.id == generation_id), None)
            if (
                producer is None
                or type(attempt) is not int
                or producer.attempt != attempt
                or attempt != run.attempts
                or producer.generation.get("finished_at") is not None
            ):
                raise ConflictException("Observation producer changed", code="RUN_LEASE_LOST")
        else:
            current = [row for row in generations if row.generation.get("finished_at") is None]
            generation_id = (
                max(current, key=lambda row: (row.generation["start_sequence"], row.created_at)).id
                if current
                else None
            )
        if not isinstance(capture, CapturedEvidence) or kind not in {"search", "query", "schema"}:
            raise InvalidRequestException("Invalid audit receipt", code="EVIDENCE_CAPTURE_INVALID")
        admitted = {}
        for asset_id in assets:
            entry = await self.forensic_entry(asset_id)
            if (
                entry is None
                or entry.tenant_id != run.tenant_id
                or entry.kind not in {"document", "dataset", "knowledge_item"}
                or "asset_ids" in run.scope
                and asset_id not in run.scope["asset_ids"]
                or run.scope.get("workspace_id")
                and entry.workspace_id != run.scope["workspace_id"]
                or run.scope.get("project_id")
                and entry.project_id != run.scope["project_id"]
            ):
                raise InvalidRequestException(
                    "Audit receipt exceeds admitted scope", code="EVIDENCE_CAPTURE_INVALID"
                )
            admitted[asset_id] = entry
        sources = [SourceReference.model_validate(row.model_dump(mode="json")) for row in capture.sources]
        if len(sources) > 500 or any(
            row.asset_id not in admitted or row.kind != admitted[row.asset_id].kind for row in sources
        ):
            raise InvalidRequestException(
                "Audit receipt exceeds admitted scope", code="EVIDENCE_CAPTURE_INVALID"
            )
        receipt_sha256 = _capture_digest(capture)
        existing = await self.assistants.runs._require_session().scalar(
            select(ToolResult.id).where(
                ToolResult.run_id == run_id,
                ToolResult.kind == "observation",
                ToolResult.payload["forensic"]["worker_id"].as_string() == worker_id,
                ToolResult.payload["forensic"]["attempt"].as_integer() == run.attempts,
                ToolResult.payload["forensic"]["receipt_sha256"].as_string() == receipt_sha256,
                ToolResult.payload["generation_id"].as_string() == generation_id,
            )
        )
        if existing is not None:
            return existing
        result_id = identifier()
        payload = {
            "asset_ids": assets,
            "generation_id": generation_id,
            "forensic": {
                "version": 1,
                "worker_id": worker_id,
                "attempt": run.attempts,
                "receipt_sha256": receipt_sha256,
            },
            "source_manifest": {
                "version": 1,
                "complete": False,
                "sources": [source_identity(row) for row in sources],
            },
        }
        # Retain work admitted before revocation; audit reads still enforce current/original authority.
        payload.update(
            await self.native_receipts(run, assets, capture, result_id, generation_id, authorized=False)
        )
        if len(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()) > 524288:
            raise InvalidRequestException("Audit receipt is too large", code="EVIDENCE_TOO_LARGE")
        await self.forensic_budget(run.id, generation_id, payload)
        await self.assistants.results.save(
            ToolResult(id=result_id, run_id=run.id, kind="observation", payload=payload)
        )
        return result_id

    @queue_source_unit
    @transactional
    async def evidence(
        self,
        run_id: str,
        worker_id: str,
        kind: str,
        data: dict,
        assets: list[str],
        *,
        capture: CapturedEvidence | None = None,
    ) -> str:
        import json

        from koinon.assistants.entities import ToolResult
        from koinon.assistants.lifecycle import identifier

        if (
            kind not in {"search", "query", "schema", "lineage", "attachment"}
            or len(json.dumps(data)) > 524288
        ):
            raise InvalidRequestException("Evidence exceeds the supported size", code="EVIDENCE_TOO_LARGE")
        if kind in {"search", "query", "schema"} and capture is None:
            from pyfly.kernel import ServiceUnavailableException

            raise ServiceUnavailableException(
                "A trusted native source receipt is required", code="EVIDENCE_PROVENANCE_REQUIRED"
            )
        run = await self.locked(run_id, worker_id)
        payload = {"data": data, "asset_ids": assets, "origin_token_id": run.access_token_id}
        if capture is not None:
            payload["source_manifest"] = await self.capture_manifest(run, kind, data, assets, capture)
            await self.locked(run_id, worker_id)
        if len(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()) > 524288:
            raise InvalidRequestException("Evidence exceeds the supported size", code="EVIDENCE_TOO_LARGE")
        result_id = identifier()
        generations = [
            row
            for row in await self.assistants.results.find_all(run_id=run_id)
            if row.kind == "generation"
            and row.payload.get("worker_id") == worker_id
            and row.payload["generation"].get("finished_at") is None
        ]
        generation_id = (
            max(generations, key=lambda row: (row.payload["generation"]["start_sequence"], row.created_at)).id
            if generations
            else None
        )
        if generation_id:
            payload["generation_id"] = generation_id
        if capture is not None:
            payload.update(await self.native_receipts(run, assets, capture, result_id, generation_id))
            from koinon.answers.facts import fact_value
            from koinon.knowledge.answer_evidence import answer_facts

            items = []
            for fact in answer_facts(capture, result_id):
                candidate = [*items, fact_value(fact)]
                sidecar = {"version": 1, "items": candidate}
                if (
                    len(
                        json.dumps(
                            {**payload, "answer_facts": sidecar}, ensure_ascii=False, allow_nan=False
                        ).encode()
                    )
                    > 524288
                ):
                    break
                items = candidate
            payload["answer_facts"] = {"version": 1, "items": items}
        if len(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()) > 524288:
            raise InvalidRequestException("Evidence exceeds the supported size", code="EVIDENCE_TOO_LARGE")
        await self.check_audit_budget(run, payload)
        result = await self.assistants.results.save(
            ToolResult(id=result_id, run_id=run_id, kind=kind, payload=payload)
        )
        language = f'root = KnowledgeAnswer([item])\nitem = Evidence("{result.id}", "auto")'
        artifact = {
            "id": result.id,
            "kind": "openui",
            "language": language,
            "complete": True,
            "run_id": run_id,
        }
        message = await self.assistants.message_repository.find_by_id(run.message_id)
        message.artifacts = [*message.artifacts, artifact]
        await self.assistants.message_repository.save(message)
        await self.assistants.record_event(run, "openui_delta", {"artifact": artifact})
        return result.id

    @queue_source_unit
    @transactional
    async def citations(self, run_id: str, worker_id: str):
        import re

        run = await self.locked(run_id, worker_id)
        await self.authorize_consumption(run, worker_id)
        message = await self.assistants.message_repository.find_by_id(run.message_id)
        admitted = {}
        for result in await self.assistants.results.find_all(run_id=run_id):
            if result.kind == "search":
                for hit in result.payload["data"].get("hits", []):
                    admitted[hit["asset_id"]] = {
                        "asset_id": hit["asset_id"],
                        "source_id": hit.get("source_id"),
                        "title": hit.get("title"),
                        "text": hit.get("text"),
                    }
        referenced = list(dict.fromkeys(re.findall(r"\[source:([^\]\s]+)\]", message.text)))
        if set(referenced) - admitted.keys():
            raise InvalidRequestException(
                "The answer referenced an unverified source", code="UNVERIFIED_CITATION"
            )
        message.citations = [admitted[asset_id] for asset_id in referenced]
        await self.assistants.message_repository.save(message)
        for citation in message.citations:
            await self.assistants.record_event(run, "citation", {"citation": citation})

    @transactional
    async def presentation(self, run_id: str, worker_id: str, preferences: dict):
        from koinon.assistants.entities import ChatMessage

        run = await self.locked(run_id, worker_id)
        presentation = {key: preferences[key] for key in ("locale", "time_zone", "response_language")}
        if preferences.get("effective_language") in {"en", "es"}:
            presentation["effective_language"] = preferences["effective_language"]
        await self.assistants.runs._require_session().execute(
            update(ChatMessage).where(ChatMessage.id == run.message_id).values(presentation=presentation)
        )
        await self.assistants.record_event(run, "message_metadata", {"presentation": presentation})

    @transactional
    async def policy(self, run_id: str, worker_id: str, value):
        from koinon.assistants.entities import ChatMessage
        from koinon.assistants.policy_dtos import AnswerPolicy

        policy = AnswerPolicy.model_validate(value).model_dump(exclude_none=True)
        run = await self.locked(run_id, worker_id)
        await self.assistants.runs._require_session().execute(
            update(ChatMessage).where(ChatMessage.id == run.message_id).values(answer_policy=policy)
        )
        await self.assistants.record_event(run, "message_metadata", {"answer_policy": policy})

    @queue_source_unit
    @transactional(read_only=True, read_from_primary=True)
    async def fact_pool(self, run_id: str, worker_id: str):
        from koinon.answers.facts import recorded_facts

        run = await self.locked(run_id, worker_id, read_only=True)
        await self.authorize_consumption(run, worker_id)
        return tuple(
            fact
            for row in await self.assistants.active_results(run)
            if row.kind in {"search", "query"}
            for fact in recorded_facts(row.payload.get("answer_facts"))
            if fact.result_id == row.id
        )

    async def authorize_consumption(self, run, worker_id):
        from types import SimpleNamespace

        from koinon.assistants.entities import ChatThread, ToolResult
        from koinon.assistants.run_sources import nested_memory_checked

        if nested_memory_checked(self.assistants, run.id, worker_id):
            return
        session = self.assistants.runs._require_session()
        actor = await session.scalar(select(ChatThread.subject).where(ChatThread.id == run.thread_id))
        token_ids = await session.scalars(
            select(ToolResult.payload["origin_token_id"].as_string()).where(ToolResult.run_id == run.id)
        )
        await self.assistants.origin_authority(
            actor,
            run.tenant_id,
            run,
            [SimpleNamespace(payload={"origin_token_id": token_id}) for token_id in set(token_ids)],
        )
        await self.assistants.authorize_results(actor, run.tenant_id, run.id)

    @queue_source_unit
    @transactional(read_only=True, read_from_primary=True)
    async def validate_answer_plan(self, run_id, worker_id, plan, language, *, private_facts=()):
        from koinon.answers.private import verified_private_facts
        from koinon.answers.rendering import render_answer

        run = await self.locked(run_id, worker_id, read_only=True)
        thread = await self.assistants.threads.find_by_id(run.thread_id)
        await self.assistants.validate_scope(thread.subject, run.tenant_id, run.scope)
        await self.assistants.authorize_results(thread.subject, run.tenant_id, run.id)
        rows = await self.assistants.active_results(run)
        access = self.assistants._attachment_access()
        refs = await access.for_run(thread.subject, run.tenant_id, thread.id, run.id) if access else ()
        private = verified_private_facts(private_facts, rows, refs)
        facts = (*await self.fact_pool(run_id, worker_id), *private)
        if plan.outcome != "product_help":
            render_answer(plan, facts, language, private_fact_ids=frozenset(fact.id for fact in private))
        return bool(facts)

    @queue_source_unit
    @transactional
    async def release_answer(
        self,
        run_id,
        worker_id,
        plan,
        language,
        *,
        private_facts=(),
        refusal_code="NO_MATCHING_EVIDENCE",
        validation=None,
    ):
        from koinon.answers.receipts import AnswerRelease, ResultPin, digest, text_digest
        from koinon.answers.rendering import render_answer
        from koinon.assistants.entities import ToolResult
        from koinon.assistants.lifecycle import identifier

        run = await self.locked(run_id, worker_id)
        thread = await self.assistants.threads.find_by_id(run.thread_id)
        agent = await self.assistants.scoped(self.assistants.agents, run.tenant_id, run.agent_id)
        provider = await self.assistants.scoped(self.assistants.providers, run.tenant_id, agent.provider_id)
        if (
            not agent.enabled
            or not provider.enabled
            or agent.revision != run.agent_revision
            or provider.revision != run.provider_revision
        ):
            raise ConflictException(
                "Agent configuration changed. Start the answer again.", code="CONFIGURATION_CHANGED"
            )
        await self.assistants.validate_scope(thread.subject, run.tenant_id, run.scope, agent.scope)
        await self.assistants.authorize_results(thread.subject, run.tenant_id, run.id)
        rows = await self.assistants.active_results(run)
        if any(row.kind == "answer_release" for row in rows):
            raise ConflictException(
                "This answer already has an immutable release", code="ANSWER_ALREADY_RELEASED"
            )
        from koinon.answers.private import verified_private_facts

        access = self.assistants._attachment_access()
        refs = await access.for_run(thread.subject, run.tenant_id, thread.id, run.id) if access else ()
        private = verified_private_facts(private_facts, rows, refs)
        facts = (*await self.fact_pool(run_id, worker_id), *private)
        product_result_id = None
        if plan.outcome == "product_help":
            from koinon.answers.product_help import render_product_help

            resolver = self.product_context.get() if self.product_context is not None else None
            if resolver is None or plan.help_topic is None:
                raise ValueError("Trusted product configuration is unavailable")
            product_context = await resolver.resolve(
                thread.subject, run.tenant_id, run.scope, agent, provider, refs
            )
            generations = [row for row in rows if row.kind == "generation"]
            if not generations or any(row.kind == "proposal" for row in rows):
                raise ValueError(
                    "Product help requires its current generation and cannot mix change proposals"
                )
            current_generation = max(
                generations, key=lambda row: (row.payload["generation"]["start_sequence"], row.created_at)
            ).id
            record = await self.assistants.results.save(
                ToolResult(
                    id=identifier(),
                    run_id=run.id,
                    kind="product_context",
                    payload={
                        "context": product_context.model_dump(mode="json"),
                        "generation_id": current_generation,
                        "origin_token_id": run.access_token_id,
                    },
                )
            )
            rows.append(record)
            product_result_id = record.id
            rendered = render_product_help(plan.help_topic, product_context, language)
        else:
            rendered = render_answer(
                plan, facts, language, private_fact_ids=frozenset(fact.id for fact in private)
            )
        if plan.outcome == "insufficient_evidence" and refusal_code != "NO_MATCHING_EVIDENCE":
            from dataclasses import replace

            from koinon.assistants.grounding import refusal_message

            allowed_codes = {
                "KNOWLEDGE_ONLY",
                "MODEL_ABSTAINED",
                "ANSWER_SELECTION_INVALID",
                "FACTUAL_EVIDENCE_REQUIRED",
                "EVIDENCE_PROVENANCE_REQUIRED",
                "EVIDENCE_UNAVAILABLE",
                "EVIDENCE_BUDGET_EXCEEDED",
                "RLM_DOCUMENT_VIEWS_REQUIRED",
                "KNOWLEDGE_RLM_UNQUALIFIED",
                "KNOWLEDGE_SETTINGS_SNAPSHOT_REQUIRED",
                "KNOWLEDGE_SETTINGS_SNAPSHOT_INVALID",
            }
            if refusal_code not in allowed_codes:
                raise ValueError("Unsupported server refusal policy")
            rendered = replace(rendered, text=refusal_message(language, refusal_code))
        generations = [row for row in rows if row.kind == "generation"]
        generation_id = (
            max(generations, key=lambda row: (row.payload["generation"]["start_sequence"], row.created_at)).id
            if generations
            else None
        )
        if plan.outcome == "answer" and generation_id is None:
            raise InvalidRequestException(
                "A factual answer needs its current generation binding", code="ANSWER_GENERATION_REQUIRED"
            )
        message = await self.assistants.message_repository.find_by_id(run.message_id)
        if message.text:
            raise ConflictException("Unreleased draft text cannot be promoted", code="ANSWER_DRAFT_PRESENT")
        policy: dict[str, object] = {
            "outcome": "product_help"
            if product_result_id
            else "grounded"
            if plan.outcome == "answer"
            else "refused",
            "code": "PRODUCT_CONFIGURATION_V1"
            if product_result_id
            else "VERIFIED_EVIDENCE_V1"
            if plan.outcome == "answer"
            else refusal_code,
        }
        if validation is not None:
            policy["validation"] = validation
        selected = {fact.result_id for fact in facts if fact.id in rendered.fact_ids}
        if product_result_id:
            selected.add(product_result_id)
        proposals = {
            row.id for row in rows if row.kind == "proposal" and row.payload.get("attempt") == run.attempts
        }
        if (
            not product_result_id
            and proposals
            and (
                rendered.fact_ids
                or refusal_code in {"NO_MATCHING_EVIDENCE", "KNOWLEDGE_ONLY", "FACTUAL_EVIDENCE_REQUIRED"}
            )
        ):
            from dataclasses import replace

            notice = (
                "Se propuso un cambio de conocimiento. Revisa su estado a continuación."
                if language.lower().startswith("es")
                else "A knowledge change was proposed. Review its status below."
            )
            rendered = replace(
                rendered, text=rendered.text + "\n\n" + notice if rendered.fact_ids else notice
            )
            if not rendered.fact_ids and refusal_code in {
                "NO_MATCHING_EVIDENCE",
                "KNOWLEDGE_ONLY",
                "FACTUAL_EVIDENCE_REQUIRED",
            }:
                policy = {"outcome": "review_required", "code": "REVIEW_REQUIRED"}
        if product_result_id:
            policy["reason"] = (
                "Identidad y capacidades a partir de la configuración registrada del producto; "
                "no son evidencia de fuentes de conocimiento."
                if language.lower().startswith("es")
                else "Identity and capabilities from recorded product configuration; "
                "these are not knowledge source evidence."
            )
        elif policy["outcome"] != "grounded":
            policy["reason"] = rendered.text
        from koinon.answers.publication import descriptor, fragments

        policy["publication"] = descriptor(rendered.text)
        artifacts = [value for value in message.artifacts if value.get("id") in selected | proposals]
        pinned = set(selected)
        if generation_id and policy["code"] == "NO_MATCHING_EVIDENCE":
            from koinon.knowledge.rlm_provenance import DOCUMENT_ABSTENTION

            pinned.update(
                row.id
                for row in rows
                if row.kind == "search"
                and row.payload.get("generation_id") == generation_id
                and row.payload.get("source_manifest", {}).get("complete") is True
                and any(
                    read.get("stage") == DOCUMENT_ABSTENTION for read in row.payload.get("native_reads", [])
                )
            )
        receipt = AnswerRelease(
            policy_version="knowledge-only-v2" if product_result_id else "knowledge-only-v1",
            run_id=run.id,
            message_id=message.id,
            tenant_id=run.tenant_id,
            generation_id=generation_id,
            publication_sequence=run.sequence + 2,
            outcome="product_help"
            if product_result_id
            else "grounded"
            if policy["outcome"] == "grounded"
            else "review_required"
            if policy["outcome"] == "review_required"
            else "refused",
            text_sha256=text_digest(rendered.text),
            citations_sha256=digest(list(rendered.citations)),
            artifacts_sha256=digest(artifacts),
            policy_sha256=digest(policy),
            fact_ids=rendered.fact_ids,
            result_pins=tuple(
                ResultPin(id=row.id, sha256=digest({"kind": row.kind, "payload": row.payload}))
                for row in rows
                if row.id in pinned
            ),
            source_refs=rendered.source_refs,
            created_at=timestamp(),
        )
        data = receipt.model_dump(mode="json")
        from koinon.answers.contexts import context_hash

        reset_sequence = await self.assistants.events.latest_reset(run.id) or 0
        seal = digest(data)
        payload = {
            "release": data,
            "seal_sha256": seal,
            "reset_sequence": reset_sequence,
            "context_sha256": context_hash(seal, reset_sequence),
            "origin_token_id": run.access_token_id,
            "generation_id": generation_id,
        }
        import json

        if len(json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()) > 524288:
            raise ValueError("The selected answer receipt exceeds the publication bound")
        await self.check_audit_budget(run, payload)
        publisher = self.proof_publisher()
        admission = current_publication() if publisher is not None else None
        release_id = admission.release_id if admission is not None else identifier()
        await self.assistants.results.save(
            ToolResult(id=release_id, run_id=run.id, kind="answer_release", payload=payload)
        )
        message.text, message.citations, message.answer_policy = (
            rendered.text,
            list(rendered.citations),
            policy,
        )
        message.artifacts = artifacts
        await self.assistants.message_repository.save(message)
        if publisher is not None:
            await publisher.publish_verified_release(admission, release_id)
        await self.assistants.record_event(run, "message_metadata", {"answer_policy": policy})
        for chunk in fragments(rendered.text):
            await self.assistants.record_event(run, "message_delta", chunk)
        for citation in rendered.citations:
            await self.assistants.record_event(run, "citation", {"citation": citation})
        for artifact in message.artifacts:
            await self.assistants.record_event(run, "openui_delta", {"artifact": artifact})
        return receipt
