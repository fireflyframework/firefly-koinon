# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Opaque owner manifest revisions over bounded identities, never protected payloads."""

from dataclasses import dataclass
from datetime import UTC, datetime
from types import SimpleNamespace

from pyfly.container import repository
from pyfly.data.relational.sqlalchemy import Repository
from sqlalchemy import or_, select, text
from sqlalchemy.engine import Row

from koinon.answers.contexts import active_result_rows
from koinon.answers.release_proof_dtos import ReleaseProofIdentity, ReleaseProofRequest, ReleaseProofSource
from koinon.assistants.entities import ChatRun, ChatThread
from koinon.assistants.run_selection import stored_selection
from koinon.assistants.source_reads import identities
from koinon.catalog.errors import AccessDenied
from koinon.evidence.reviews import digest
from koinon.security.authority import primary_authority


def recorded_unavailable():
    return AccessDenied("This evidence is unavailable in the selected context", code="EVIDENCE_UNAVAILABLE")


def recorded_contributors(
    requests: tuple[ReleaseProofRequest, ...],
    proofs: tuple[ReleaseProofIdentity, ...],
) -> tuple[ReleaseProofSource, tuple[ReleaseProofIdentity, ...]]:
    """Require the independently discovered complete set before selecting a requested source."""
    expected = {request.release_result_id: request for request in requests}
    actual = {proof.header.release_result_id: proof for proof in proofs}
    if (
        not requests
        or len(requests) > 200
        or len(expected) != len(requests)
        or len(actual) != len(proofs)
        or actual.keys() != expected.keys()
        or len({request.source_reference_id for request in requests}) != 1
    ):
        raise recorded_unavailable()
    contributors = []
    source = None
    for identifier, request in expected.items():
        proof = actual[identifier]
        header = proof.header
        if any(
            getattr(header, name) != getattr(request, name)
            for name in (
                "tenant_id",
                "owner_subject",
                "thread_id",
                "run_id",
                "message_id",
                "projection_version",
            )
        ):
            raise recorded_unavailable()
        current = proof.source
        if current is None:
            continue
        if (
            not header.provenance_complete
            or current.source_reference_id != request.source_reference_id
            or current.kind != "document"
            or not current.source_id
            or not current.source_version_id
            or not current.extraction_id
            or not current.source_part_id
            or not current.source_part_sha256
        ):
            raise recorded_unavailable()
        if source is not None and current.model_dump(exclude={"supporting_result_ids"}) != source.model_dump(
            exclude={"supporting_result_ids"}
        ):
            raise recorded_unavailable()
        source = current
        contributors.append(proof)
    if source is None:
        raise recorded_unavailable()
    return source, tuple(contributors)


def identity_value(value):
    if isinstance(value, bytes | memoryview):
        return {"sha256": bytes(value).hex()}
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise AccessDenied("This evidence is unavailable", code="EVIDENCE_UNAVAILABLE")
        return {"timestamp": value.astimezone(UTC).isoformat()}
    if isinstance(value, tuple | list | Row):
        return [identity_value(item) for item in value]
    if isinstance(value, dict):
        return {key: identity_value(item) for key, item in value.items()}
    if value is None or isinstance(value, str | int | bool):
        return value
    raise AccessDenied("This evidence is unavailable", code="EVIDENCE_UNAVAILABLE")


def manifest_identity_revision(actor, tenant, thread, messages, identity):
    return digest(
        {
            "domain": "koinon.owner-evidence-manifest.identity.v1",
            "actor": actor,
            "tenant": tenant,
            "thread": thread,
            "messages": sorted(messages),
            "identity": identity_value(identity),
        }
    )


@dataclass(frozen=True)
class RecordedContextIdentity:
    owner: str
    tenant: str
    thread_id: str
    message_ids: tuple[str, ...]
    fingerprint: str
    requests: tuple[ReleaseProofRequest, ...]
    selections: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class RecordedShareIdentity:
    share_id: str
    owner: str
    tenant: str
    thread_id: str
    revision: str
    fingerprint: str
    creator_token_id: str | None
    originating_token_ids: tuple[str, ...]
    source_identity_json: str
    messages_json: str
    memory_bindings_json: str
    memory_transfer_consented: bool
    binding_originals_sha256: str | None = None


def _release_requests(owner, tenant, thread, messages, run_rows, selector_rows, resets, source):
    """Use the original active-result selector over projected identity fields only."""
    requests = []
    for run in run_rows:
        if run.message_id not in messages:
            continue
        own = [row for row in selector_rows if row.run_id == run.id]
        values = [
            SimpleNamespace(
                id=row.id,
                run_id=row.run_id,
                kind=row.kind,
                created_at=row.created_at,
                payload={
                    "generation_id": row.generation_id,
                    "generation": {"start_sequence": row.start_sequence},
                    "reset_sequence": row.reset_sequence,
                    "release": {"publication_sequence": row.publication_sequence},
                    "seal_sha256": row.seal_sha256,
                    "context_sha256": row.context_sha256,
                },
            )
            for row in own
        ]
        active = active_result_rows(
            values,
            reset=resets.get(run.id),
            run_id=run.id,
            artifacts=[{"id": row.id, "run_id": run.id} for row in own if row.artifact],
        )
        generations = [row for row in active if row.kind == "generation"]
        generation = (
            max(
                generations,
                key=lambda row: (row.payload["generation"]["start_sequence"], row.created_at),
            ).id
            if generations
            else None
        )
        candidates = [
            row
            for row in active
            if row.kind == "answer_release" and row.payload["generation_id"] == generation
        ]
        if not candidates:
            raise recorded_unavailable()
        for row in candidates:
            requests.append(
                ReleaseProofRequest(
                    tenant_id=tenant,
                    owner_subject=owner,
                    thread_id=thread,
                    run_id=run.id,
                    message_id=run.message_id,
                    release_result_id=row.id,
                    source_reference_id=source,
                )
            )
    if not requests or len(requests) > 200:
        raise recorded_unavailable()
    return tuple(requests)


@repository(name="evidence.history_identity")
class EvidenceHistoryIdentity(Repository[ChatThread, str]):
    async def selection(self, owner, tenant, thread, messages):
        """Capture original request intent without loading retained outputs or current defaults."""
        if not 1 <= len(messages) <= 200 or len(set(messages)) != len(messages):
            raise recorded_unavailable()
        async with primary_authority(fresh=True):
            session = self._require_session()
            if session.get_bind().dialect.name != "postgresql":
                raise recorded_unavailable()
            run_ids = tuple(
                await session.scalars(
                    select(ChatRun.id)
                    .join(ChatThread, ChatThread.id == ChatRun.thread_id)
                    .where(
                        ChatThread.subject == owner,
                        ChatThread.tenant_id == tenant,
                        ChatThread.deleted_at.is_(None),
                        ChatRun.thread_id == thread,
                        ChatRun.tenant_id == tenant,
                        or_(ChatRun.message_id.in_(messages), ChatRun.user_message_id.in_(messages)),
                    )
                    .order_by(ChatRun.id)
                    .limit(201)
                )
            )
            if len(run_ids) > 200:
                raise recorded_unavailable()
            size = await session.scalar(
                text(
                    "SELECT coalesce(sum(octet_length(reader_source_selection::text)),0) "
                    "FROM public.koinon_chat_runs WHERE id=ANY(:runs)"
                ),
                {"runs": list(run_ids)},
            )
            if size > 4 * 1024 * 1024:
                raise recorded_unavailable()
            values = tuple(
                stored_selection(value)
                for value in await session.scalars(
                    select(ChatRun.reader_source_selection)
                    .where(ChatRun.id.in_(run_ids))
                    .order_by(ChatRun.id)
                )
            )
            if values and any(value != values[0] for value in values):
                raise recorded_unavailable()
            return values[0] if values else stored_selection(None)

    async def output_identities(self, requests):
        if not requests or len(requests) > 200:
            raise recorded_unavailable()
        async with primary_authority(fresh=True):
            rows = tuple(
                (
                    await self._require_session().execute(
                        text(
                            "SELECT r.id AS release_result_id,m.id AS message_id,m.role,"
                            "encode(sha256(convert_to(m.text,'UTF8')),'hex') AS text_sha256,"
                            "(SELECT jsonb_agg(p->>'id' ORDER BY p->>'id') FROM "
                            "jsonb_array_elements(r.payload::jsonb->'release'->'result_pins') p) "
                            "AS result_ids,"
                            "(SELECT jsonb_agg(p->>'id' ORDER BY p->>'id') FROM "
                            "jsonb_array_elements(r.payload::jsonb->'release'->'source_refs') p) "
                            "AS source_ids FROM public.koinon_chat_tool_results r "
                            "JOIN public.koinon_chat_runs u ON u.id=r.run_id "
                            "JOIN public.koinon_chat_messages m ON m.id=u.message_id "
                            "WHERE r.id=ANY(:releases) AND r.kind='answer_release' ORDER BY r.id"
                        ),
                        {"releases": [item.release_result_id for item in requests]},
                    )
                ).all()
            )
            if {row.release_result_id for row in rows} != {item.release_result_id for item in requests}:
                raise recorded_unavailable()
            return rows

    async def recorded(self, owner, tenant, thread, messages, source, *, run_id=None):
        if not 1 <= len(messages) <= 200 or len(set(messages)) != len(messages):
            raise recorded_unavailable()
        async with primary_authority(fresh=True):
            session = self._require_session()
            if session.get_bind().dialect.name != "postgresql":
                raise recorded_unavailable()
            selected_runs = (
                select(ChatRun.id)
                .where(
                    ChatRun.thread_id == thread,
                    ChatRun.tenant_id == tenant,
                    or_(ChatRun.message_id.in_(messages), ChatRun.user_message_id.in_(messages)),
                )
                .limit(201)
            )
            if run_id is not None:
                selected_runs = selected_runs.where(ChatRun.id == run_id)
            run_ids = tuple(await session.scalars(selected_runs))
            if not run_ids or len(run_ids) > 200:
                raise recorded_unavailable()
            byte_count = await session.scalar(
                text(
                    "SELECT (SELECT octet_length(scope::text) FROM public.koinon_chat_threads "
                    "WHERE id=:thread)+coalesce(sum(octet_length(scope::text)+"
                    "coalesce(octet_length(reader_source_selection::text),0)),0) "
                    "FROM public.koinon_chat_runs WHERE id=ANY(:runs)"
                ),
                {"runs": list(run_ids), "thread": thread},
            )
            if byte_count > 4 * 1024 * 1024:
                raise recorded_unavailable()
            selection = {"message_ids": tuple(messages)}
            if run_id is not None:
                selection["run_ids"] = run_ids
            captured = await identities(session, owner, tenant, thread, selection)
            selected_messages = {row[0]: row for row in captured[2] if row[0] in messages}
            if set(selected_messages) != set(messages) or any(
                row[1] not in {"user", "assistant"} or row[2] not in {"completed", "failed", "cancelled"}
                for row in selected_messages.values()
            ):
                raise recorded_unavailable()
            run_rows = tuple(
                (
                    await session.execute(
                        select(
                            ChatRun.id,
                            ChatRun.message_id,
                            ChatRun.reader_source_selection,
                        )
                        .where(ChatRun.id.in_(run_ids))
                        .order_by(ChatRun.id)
                    )
                ).all()
            )
            if {row[0] for row in selected_messages.values() if row[1] == "assistant"} - {
                row.message_id for row in run_rows
            }:
                raise recorded_unavailable()
            selectors = tuple(
                (
                    await session.execute(
                        text(
                            "SELECT r.id,r.run_id,r.kind,r.created_at,"
                            "r.payload->>'generation_id' AS generation_id,"
                            "(r.payload->'generation'->>'start_sequence')::bigint AS start_sequence,"
                            "(r.payload->>'reset_sequence')::bigint AS reset_sequence,"
                            "(r.payload->'release'->>'publication_sequence')::bigint AS publication_sequence,"
                            "r.payload->>'seal_sha256' AS seal_sha256,"
                            "r.payload->>'context_sha256' AS context_sha256,"
                            "EXISTS(SELECT FROM jsonb_array_elements(coalesce(m.artifacts::jsonb,'[]')) a "
                            "WHERE a->>'id'=r.id AND a->>'run_id'=r.run_id) AS artifact "
                            "FROM public.koinon_chat_tool_results r "
                            "JOIN public.koinon_chat_runs u ON u.id=r.run_id "
                            "JOIN public.koinon_chat_messages m ON m.id=u.message_id "
                            "WHERE r.run_id=ANY(:runs) ORDER BY r.id LIMIT 2001"
                        ),
                        {"runs": list(run_ids)},
                    )
                ).all()
            )
            if len(selectors) > 2000:
                raise recorded_unavailable()
            resets = dict(
                (
                    await session.execute(
                        text(
                            "SELECT run_id,max(sequence) FROM public.koinon_chat_events "
                            "WHERE run_id=ANY(:runs) AND type='message_reset' GROUP BY run_id"
                        ),
                        {"runs": list(run_ids)},
                    )
                ).all()
            )
            requests = _release_requests(owner, tenant, thread, messages, run_rows, selectors, resets, source)
            selections = tuple(
                (row.id, stored_selection(row.reader_source_selection).model_dump_json()) for row in run_rows
            )
            fingerprint = manifest_identity_revision(owner, tenant, thread, messages, captured)
            return RecordedContextIdentity(
                owner, tenant, thread, tuple(messages), fingerprint, requests, selections
            )

    async def run_thread(self, owner, tenant, run_id, message_id):
        async with primary_authority(fresh=True):
            value = await self._require_session().scalar(
                select(ChatRun.thread_id)
                .join(
                    ChatThread,
                    ChatThread.id == ChatRun.thread_id,
                )
                .where(
                    ChatRun.id == run_id,
                    ChatRun.message_id == message_id,
                    ChatRun.tenant_id == tenant,
                    ChatThread.tenant_id == tenant,
                    ChatThread.subject == owner,
                    ChatThread.deleted_at.is_(None),
                )
            )
            if value is None:
                raise recorded_unavailable()
            return value

    async def revision(self, actor, tenant, thread, messages):
        if not 1 <= len(messages) <= 200 or len(set(messages)) != len(messages):
            raise AccessDenied("This evidence is unavailable", code="EVIDENCE_UNAVAILABLE")
        async with primary_authority(fresh=True):
            session = self._require_session()
            if session.get_bind().dialect.name != "postgresql":
                # Identity fingerprints are deliberately not fabricated by compatibility databases.
                raise AccessDenied("This evidence is unavailable", code="EVIDENCE_UNAVAILABLE")
            captured = await identities(session, actor, tenant, thread, {"message_ids": tuple(messages)})
            if not set(messages).issubset(row[0] for row in captured[2]):
                raise AccessDenied("This evidence is unavailable", code="EVIDENCE_UNAVAILABLE")
        return manifest_identity_revision(actor, tenant, thread, messages, captured)
