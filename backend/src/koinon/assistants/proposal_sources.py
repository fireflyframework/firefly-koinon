# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Private, invocation-bound source admission for catalog proposals."""

import asyncio
import copy
import json
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import wraps
from inspect import signature
from types import SimpleNamespace
from typing import TYPE_CHECKING

from pydantic_core import to_jsonable_python
from pyfly.data.transaction import current_unit_of_work
from pyfly.data.transaction.unit_of_work import UnitOfWork
from pyfly.kernel import ConflictException, ServiceUnavailableException
from pyfly.security.context import SecurityContext
from pyfly.security.context_holder import SecurityContextHolder
from sqlalchemy import JSON, String, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB

from koinon.assistants.entities import ChatEvent, ChatMessage, ChatRun, ChatThread, ToolResult
from koinon.assistants.memory.entities import ChatMemoryManifest
from koinon.assistants.run_selection import confirm_selection, operation_for_run
from koinon.catalog.entities import CatalogEntry
from koinon.catalog.errors import AccessDenied
from koinon.integrations.content_sources.errors import SourceError
from koinon.integrations.content_sources.lifecycle import _no_remote_unit
from koinon.integrations.content_sources.read_context import reader_source_scope, reader_source_snapshot
from koinon.security.authority import primary_authority

if TYPE_CHECKING:
    from koinon.assistants.proposals import CatalogProposals
    from koinon.integrations.content_sources.read_service import SourceReader, SourceReadOperation


@dataclass(frozen=True)
class _RunIdentity:
    id: str
    tenant_id: str
    thread_id: str
    message_id: str
    user_message_id: str
    scope: dict
    sequence: int
    status: str
    attempts: int
    access_token_id: str | None
    worker_id: str | None
    lease_until: datetime | None
    agent_id: str
    agent_revision: int
    provider_revision: int
    reader_source_selection: dict | None
    subject: str
    revision: int
    thread_scope: dict


def _hash(column):
    return func.sha256(func.convert_to(cast(column, String), "UTF8"))


def _frozen(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class _Identity:
    run: _RunIdentity
    results: tuple
    messages: tuple
    memory: tuple
    reset: int | None
    active_result_ids: tuple
    origin_ids: tuple


async def _origin_identities(session, run, reset):
    """Apply retained-result selection to identity fields, without loading result bodies."""
    from koinon.answers.contexts import active_result_rows

    rows = (
        await session.execute(
            select(
                ToolResult.id,
                ToolResult.kind,
                ToolResult.created_at,
                ToolResult.payload["origin_token_id"].as_string(),
                ToolResult.payload["generation_id"].as_string(),
                ToolResult.payload["generation"]["start_sequence"].as_integer(),
                ToolResult.payload["reset_sequence"].as_integer(),
                ToolResult.payload["release"]["publication_sequence"].as_integer(),
                ToolResult.payload["seal_sha256"].as_string(),
                ToolResult.payload["context_sha256"].as_string(),
            )
            .where(ToolResult.run_id == run.id)
            .order_by(ToolResult.id)
            .limit(2001)
        )
    ).all()
    if len(rows) > 2000:
        raise SourceError("size_exceeded")
    values = [
        SimpleNamespace(
            id=row[0],
            kind=row[1],
            created_at=row[2],
            payload={
                "origin_token_id": row[3],
                "generation_id": row[4],
                "generation": {"start_sequence": row[5]},
                "reset_sequence": row[6],
                "release": {"publication_sequence": row[7]},
                "seal_sha256": row[8],
                "context_sha256": row[9],
            },
        )
        for row in rows
    ]
    artifacts = func.jsonb_array_elements(cast(ChatMessage.artifacts, JSONB)).table_valued(
        "value", joins_implicitly=True
    )
    artifact_ids = tuple(
        await session.scalars(
            select(cast(artifacts.c.value, JSONB)["id"].astext)
            .select_from(ChatMessage, artifacts)
            .where(
                ChatMessage.id == run.message_id,
                cast(artifacts.c.value, JSONB)["run_id"].astext == run.id,
                cast(artifacts.c.value, JSONB)["id"].astext.in_([row.id for row in values]),
            )
        )
    )
    active = active_result_rows(
        values,
        reset=reset,
        run_id=run.id,
        artifacts=[{"id": identifier, "run_id": run.id} for identifier in artifact_ids],
    )
    origins = {row.payload["origin_token_id"] for row in active}
    origins.add(run.access_token_id)
    generation = (
        select(ToolResult.id)
        .where(
            ToolResult.run_id == run.id,
            ToolResult.kind == "generation",
            or_(
                literal(reset).is_(None),
                ToolResult.payload["generation"]["start_sequence"].as_integer() >= reset,
            )
            if reset is not None
            else literal(True),
        )
        .order_by(
            ToolResult.payload["generation"]["start_sequence"].as_integer().desc(),
            ToolResult.created_at.desc(),
            ToolResult.id.desc(),
        )
        .limit(1)
        .scalar_subquery()
    )
    origins.update(
        await session.scalars(
            select(ChatMemoryManifest.manifest_json["origin_token_id"].as_string()).where(
                ChatMemoryManifest.generation_id == generation
            )
        )
    )
    dependencies = func.jsonb_array_elements(
        cast(ChatMemoryManifest.manifest_json["dependencies"], JSONB)
    ).table_valued("value", joins_implicitly=True)
    origins.update(
        await session.scalars(
            select(cast(dependencies.c.value, JSONB)["origin_token_id"].astext)
            .select_from(ChatMemoryManifest, dependencies)
            .where(ChatMemoryManifest.generation_id == generation)
        )
    )
    return tuple(sorted(row.id for row in active)), tuple(sorted(origins - {None}))


async def _identity(assistants, run_id, actor=None, tenant=None):
    session = assistants.runs._require_session()
    # Protected body comparisons require the production database's native hashes.
    if session.get_bind().dialect.name != "postgresql":
        raise SourceError("unavailable")
    run = (
        await session.execute(
            select(
                ChatRun.id,
                ChatRun.tenant_id,
                ChatRun.thread_id,
                ChatRun.message_id,
                ChatRun.user_message_id,
                ChatRun.scope,
                ChatRun.sequence,
                ChatRun.status,
                ChatRun.attempts,
                ChatRun.access_token_id,
                ChatRun.worker_id,
                ChatRun.lease_until,
                ChatRun.agent_id,
                ChatRun.agent_revision,
                ChatRun.provider_revision,
                ChatRun.reader_source_selection,
                ChatThread.subject,
                ChatThread.revision,
                ChatThread.scope.label("thread_scope"),
            )
            .join(ChatThread, ChatThread.id == ChatRun.thread_id)
            .where(
                ChatRun.id == run_id,
                ChatThread.deleted_at.is_(None),
                ChatThread.tenant_id == ChatRun.tenant_id,
            )
        )
    ).first()
    if (
        run is None
        or actor is not None
        and run.subject != actor
        or tenant is not None
        and run.tenant_id != tenant
    ):
        raise AccessDenied("Proposal is unavailable in this answer", code="PROPOSAL_UNAVAILABLE")
    results = tuple(
        (
            await session.execute(
                select(
                    ToolResult.id,
                    ToolResult.kind,
                    _hash(ToolResult.payload),
                    ToolResult.payload["origin_token_id"].as_string(),
                )
                .where(ToolResult.run_id == run_id)
                .order_by(ToolResult.id)
                .limit(2001)
            )
        ).all()
    )
    messages = tuple(
        (
            await session.execute(
                select(
                    ChatMessage.id,
                    ChatMessage.role,
                    ChatMessage.status,
                    _hash(ChatMessage.text),
                    _hash(ChatMessage.artifacts),
                    _hash(ChatMessage.citations),
                    _hash(ChatMessage.answer_policy),
                    _hash(ChatMessage.presentation),
                )
                .where(
                    ChatMessage.id.in_((run.message_id, run.user_message_id)),
                    ChatMessage.thread_id == run.thread_id,
                )
                .order_by(ChatMessage.id)
            )
        ).all()
    )
    memory = tuple(
        (
            await session.execute(
                select(
                    ChatMemoryManifest.id,
                    ChatMemoryManifest.generation_id,
                    ChatMemoryManifest.manifest_sha256,
                    _hash(ChatMemoryManifest.manifest_json),
                )
                .where(ChatMemoryManifest.run_id == run_id)
                .order_by(ChatMemoryManifest.id)
                .limit(101)
            )
        ).all()
    )
    if len(results) > 2000 or len(memory) > 100:
        raise SourceError("size_exceeded")
    if len(messages) != 2:
        raise SourceError("authority_changed")
    reset = await session.scalar(
        select(func.max(ChatEvent.sequence)).where(
            ChatEvent.run_id == run_id, ChatEvent.type == "message_reset"
        )
    )
    active, origins = await _origin_identities(session, run, reset)
    return _Identity(_RunIdentity(*run), results, messages, memory, reset, active, origins)


async def _target(assistants, identity, arguments):
    if "asset_id" in arguments:
        return arguments["asset_id"]
    row = (
        await assistants.results._require_session().execute(
            select(
                ToolResult.payload["data"]["asset_id"].as_string(),
                ToolResult.payload["attempt"].as_integer(),
            ).where(
                ToolResult.id == arguments["proposal_id"],
                ToolResult.run_id == identity.run.id,
                ToolResult.kind == "proposal",
            )
        )
    ).first()
    if row is None or not row[0]:
        raise AccessDenied("Proposal is unavailable in this answer", code="PROPOSAL_UNAVAILABLE")
    artifacts = func.jsonb_array_elements(cast(ChatMessage.artifacts, JSONB)).table_valued(
        "value", joins_implicitly=True
    )
    active = await assistants.results._require_session().scalar(
        select(ChatMessage.id).where(
            ChatMessage.id == identity.run.message_id,
            select(literal(1))
            .select_from(artifacts)
            .where(
                cast(artifacts.c.value, JSONB)["id"].astext == arguments["proposal_id"],
                cast(artifacts.c.value, JSONB)["run_id"].astext == identity.run.id,
            )
            .exists(),
        )
    )
    if row[1] != identity.run.attempts or active is None:
        from pyfly.kernel import ConflictException

        raise ConflictException("The proposal belongs to an earlier attempt", code="PROPOSAL_SUPERSEDED")
    return row[0]


async def _lock(assistants, identity, entry_ids):
    session = assistants.runs._require_session()
    for entity, predicate in (
        (CatalogEntry, CatalogEntry.id.in_(entry_ids)),
        (ChatThread, ChatThread.id == identity.run.thread_id),
        (ChatRun, ChatRun.id == identity.run.id),
        (ChatMessage, ChatMessage.id.in_((identity.run.message_id, identity.run.user_message_id))),
        (ToolResult, ToolResult.run_id == identity.run.id),
    ):
        await session.execute(select(entity.id).where(predicate).order_by(entity.id).with_for_update())


async def _local_entries(assistants, tenant, identifiers):
    """Equivalent bounded placement/revision identity for a proven local-only deployment."""
    if len(identifiers) > 1000:
        raise SourceError("size_exceeded")
    entry = CatalogEntry
    ancestors = (
        select(entry.id, entry.parent_id, literal(0).label("depth"))
        .where(entry.tenant_id == tenant, entry.id.in_(identifiers))
        .cte("proposal_ancestors", recursive=True)
    )
    ancestors = ancestors.union_all(
        select(entry.id, entry.parent_id, ancestors.c.depth + 1)
        .join(ancestors, entry.id == ancestors.c.parent_id)
        .where(entry.tenant_id == tenant, ancestors.c.depth < 16)
    )
    rows = tuple(
        (
            await assistants.runs._require_session().execute(
                select(
                    entry.id,
                    entry.parent_id,
                    entry.kind,
                    entry.workspace_id,
                    entry.project_id,
                    entry.status,
                    entry.mutation_revision,
                )
                .where(entry.tenant_id == tenant, entry.id.in_(select(ancestors.c.id)))
                .order_by(entry.id)
                .limit(16001)
            )
        ).all()
    )
    if len(rows) > 16000:
        raise SourceError("size_exceeded")
    by_id = {row.id: row for row in rows}
    for identifier in identifiers:
        seen = set()
        while identifier is not None:
            if identifier not in by_id or identifier in seen or len(seen) >= 16:
                raise SourceError("access_denied")
            seen.add(identifier)
            identifier = by_id[identifier].parent_id
    return rows


async def _refresh_credentials(value):
    """Refresh authority ORM objects without introducing credential lock inversions."""
    from koinon.authorized_applications.entities import AuthorizedApplication
    from koinon.mcp_applications.entities import McpOAuthClientRegistration
    from koinon.tokens.entities import PersonalToken

    session = value.session
    identifiers = {row[3] for row in value.identity.results}
    identifiers.update(value.memory_origins)
    memory_origins = set(
        await session.scalars(select(ChatRun.access_token_id).where(ChatRun.id.in_(value.memory_runs)))
    )
    memory_origins.update(
        await session.scalars(
            select(ToolResult.payload["origin_token_id"].as_string()).where(
                ToolResult.id.in_(value.memory_results)
            )
        )
    )
    value.memory_origins.update(identifier for identifier in memory_origins if identifier is not None)
    identifiers.update(memory_origins)
    identifiers.add(value.identity.run.access_token_id)
    context = SecurityContextHolder.get_context()
    identifiers.add(context.attributes.get("koinon_token_id") if context else None)
    # Memory-origin credentials can differ from the current run's origin.
    identifiers.update(
        await session.scalars(
            select(ChatMemoryManifest.manifest_json["origin_token_id"].as_string()).where(
                ChatMemoryManifest.run_id == value.identity.run.id
            )
        )
    )
    token_ids = identifiers - {None}
    tokens = tuple(
        await session.scalars(
            select(PersonalToken)
            .where(PersonalToken.id.in_(token_ids))
            .execution_options(populate_existing=True)
        )
    )

    # A populate-existing query cannot refresh rows that disappeared. Remove only those
    # cached dependencies so the real policy's session.get observes their absence.
    def forget_missing(entity, requested, observed, *, key="id"):
        missing = requested - {getattr(row, key) for row in observed}
        for row in tuple(session.identity_map.values()):
            if isinstance(row, entity) and getattr(row, key) in missing:
                session.expunge(row)

    forget_missing(PersonalToken, token_ids, tokens)
    application_ids = {row.authorized_application_id for row in tokens} - {None}
    apps = tuple(
        await session.scalars(
            select(AuthorizedApplication)
            .where(AuthorizedApplication.id.in_(application_ids))
            .execution_options(populate_existing=True)
        )
    )
    forget_missing(AuthorizedApplication, application_ids, apps)
    client_ids = {row.client_id for row in apps}
    registrations = tuple(
        await session.scalars(
            select(McpOAuthClientRegistration)
            .where(McpOAuthClientRegistration.client_id.in_(client_ids))
            .execution_options(populate_existing=True)
        )
    )
    forget_missing(McpOAuthClientRegistration, client_ids, registrations, key="client_id")


@dataclass(eq=False)
class _Admission:
    proposals: "CatalogProposals"
    command: str
    arguments: dict
    identity: _Identity
    reader: "SourceReader | None"
    operation: "SourceReadOperation | None"
    target: str
    candidates: tuple
    entry_state: tuple
    comparisons: tuple = ()
    task: object = field(default_factory=asyncio.current_task)
    unit: UnitOfWork | None = field(default_factory=lambda: current_unit_of_work("primary"))
    active: bool = True
    memory_consumed: bool = False
    memory_proof: "_MemoryProof | None" = None
    memory_recheck: Callable[[], Awaitable[None]] | None = None
    current_authority: object | None = None
    local_authority: object | None = None
    memory_origins: set[str] = field(default_factory=set)
    memory_runs: set[str] = field(default_factory=set)
    memory_results: set[str] = field(default_factory=set)
    mutation_consumed: bool = False
    expected_payload: dict | None = None
    expected_artifacts: list | None = None
    expected_patch: dict | None = None
    expected_proposal: str | None = None
    changed: bool = False
    bound_session: object = field(init=False)

    def __post_init__(self):
        self.bound_session = self.session

    @property
    def assistants(self):
        return self.proposals.assistants

    @property
    def session(self):
        return self.assistants.runs._require_session()

    def check(self):
        if (
            _current.get() is not self
            or self not in _live_admissions
            or not self.active
            or self.task is not asyncio.current_task()
            or self.unit is not current_unit_of_work("primary")
            or self.unit is None
            or self.unit.completed
            or self.session is not self.bound_session
            or _live_admissions.get(self) != self.binding()
            or _expected_changes.get(self) != self.expected_change()
        ):
            raise SourceError("authority_changed")

    def binding(self):
        return (
            self.proposals,
            self.command,
            _frozen(to_jsonable_python(self.arguments)),
            id(self.identity),
            _frozen(to_jsonable_python(self.identity.run)),
            tuple(tuple(row) for row in self.identity.results),
            tuple(tuple(row) for row in self.identity.messages),
            tuple(tuple(row) for row in self.identity.memory),
            self.identity.reset,
            tuple(self.identity.active_result_ids),
            tuple(self.identity.origin_ids),
            self.reader,
            self.operation,
            self.target,
            self.candidates,
            tuple(tuple(row) for row in self.entry_state),
            self.task,
            self.unit,
            self.bound_session,
        )

    def expected_change(self):
        return (
            self.changed,
            self.mutation_consumed,
            self.expected_proposal,
            _frozen(self.expected_patch),
            _frozen(self.expected_payload),
            _frozen(self.expected_artifacts),
        )


_current: ContextVar[_Admission | None] = ContextVar("catalog_proposal_admission", default=None)
_live_admissions: dict[_Admission, tuple] = {}
_expected_changes: dict[_Admission, tuple] = {}
_current_authorities: dict[_Admission, object] = {}
_local_authorities: dict[_Admission, object] = {}


@dataclass(eq=False, frozen=True)
class _MemoryProof:
    admission: _Admission
    session: object


@dataclass(eq=False, frozen=True)
class _LocalAuthority:
    admission: _Admission
    session: object


def identity_policy(subject=None, tenant_id=None):
    """Select identity loaders only inside this exact, unfinished policy admission."""
    value = _current.get()
    if value is None:
        return None
    value.check()
    row = value.identity.run
    if subject is not None and subject != row.subject or tenant_id is not None and tenant_id != row.tenant_id:
        raise SourceError("authority_changed")
    if value.local_authority is None:
        if value in _local_authorities:
            raise SourceError("authority_changed")
        return value
    _check_local_authority(value)
    return None


def _check_local_authority(value):
    value.check()
    proof = value.local_authority
    if (
        type(proof) is not _LocalAuthority
        or _local_authorities.get(value) is not proof
        or proof.admission is not value
        or proof.session is not value.session
    ):
        raise SourceError("authority_changed")


def complete_local_authority(proof):
    check_memory_proof(proof)
    value = proof.admission
    if (
        value.current_authority is None
        or _current_authorities.get(value) is not value.current_authority
        or value.local_authority is not None
    ):
        raise SourceError("authority_changed")
    value.local_authority = _LocalAuthority(value, value.session)
    _local_authorities[value] = value.local_authority


async def owned_proposal_run(assistants, subject, tenant_id, run_id, *, lock=False):
    value = _current.get()
    if value is None:
        raise SourceError("authority_changed")
    _check_local_authority(value)
    if (
        assistants is not value.assistants
        or (subject, tenant_id, run_id)
        != (value.identity.run.subject, value.identity.run.tenant_id, value.identity.run.id)
        or value.memory_consumed
        and value.memory_recheck is None
    ):
        raise SourceError("authority_changed")
    return await assistants.owned_run(subject, tenant_id, run_id, lock=lock, require_origin=False)


async def consume_memory_admission(actor, tenant, identifiers, *, captures=(), reader=None):
    value = _current.get()
    if value is None:
        return None
    value.check()
    if (
        captures
        or value.memory_consumed
        or reader is not value.reader
        or (actor, tenant, tuple(identifiers))
        != (value.identity.run.subject, value.identity.run.tenant_id, (value.identity.run.id,))
    ):
        raise SourceError("authority_changed")
    if await _identity(value.assistants, value.identity.run.id) != value.identity:
        raise SourceError("authority_changed")
    value.memory_consumed = True
    proof = _MemoryProof(value, value.session)
    value.memory_proof = proof
    return proof


def check_memory_proof(proof):
    value = _current.get()
    if (
        value is None
        or not isinstance(proof, _MemoryProof)
        or proof is not value.memory_proof
        or proof.admission is not value
        or proof.session is not value.session
        or not value.memory_consumed
    ):
        raise SourceError("authority_changed")
    value.check()


def register_memory_recheck(proof, callback, origins=()):
    check_memory_proof(proof)
    value = proof.admission
    if value.memory_recheck is not None:
        raise SourceError("authority_changed")
    value.memory_recheck = callback
    value.memory_origins.update(identifier for identifier in origins if identifier is not None)


async def observe_memory_credentials(proof, values):
    check_memory_proof(proof)
    admission = proof.admission
    admission.memory_origins.update(value.origin_token_id for value in values if value.origin_token_id)
    admission.memory_origins.update(
        ref.origin_token_id for value in values for ref in value.dependencies if ref.origin_token_id
    )
    admission.memory_runs.update(ref.run_id for value in values for ref in value.dependencies)
    admission.memory_results.update(
        pin.id for value in values for ref in value.dependencies for pin in ref.result_pins
    )
    await _refresh_credentials(admission)


def record_change(proposal_id, payload, *, artifacts=None, patch=None):
    value = _current.get()
    if value is None:
        raise SourceError("authority_changed")
    value.check()
    if value.command == "get" or value.changed:
        raise SourceError("authority_changed")
    if value.command == "confirm" and _frozen(patch) != _frozen(value.expected_patch):
        raise SourceError("authority_changed")
    value.changed = True
    value.expected_proposal = proposal_id
    value.expected_payload = copy.deepcopy(payload)
    value.expected_artifacts = copy.deepcopy(artifacts)
    value.expected_patch = copy.deepcopy(patch)
    _expected_changes[value] = value.expected_change()


def prepare_mutation(patch):
    value = _current.get()
    if value is None:
        raise SourceError("authority_changed")
    value.check()
    if value.command != "confirm" or value.expected_patch is not None or set(patch) - {"name", "description"}:
        raise SourceError("authority_changed")
    value.expected_patch = copy.deepcopy(patch)
    _expected_changes[value] = value.expected_change()


async def consume_mutation(catalog, *, actor, tenant, action, target, changes):
    value = _current.get()
    if value is None:
        return False
    value.check()
    if (
        value.command != "confirm"
        or value.mutation_consumed
        or action != "update"
        or catalog is not value.assistants.catalog
        or target != value.target
        or (actor, tenant) != (value.identity.run.subject, value.identity.run.tenant_id)
        or value.expected_patch is None
        or _frozen(changes) != _frozen(value.expected_patch)
    ):
        raise SourceError("authority_changed")
    policy = catalog.source_policy.get() if catalog.source_policy is not None else None
    if policy is not value.reader:
        raise SourceError("authority_changed")
    await _confirm_entries(value)
    value.check()
    value.mutation_consumed = True
    _expected_changes[value] = value.expected_change()
    return True


async def _confirm_entries(value, *, after=False):
    expected = value.entry_state
    if after and value.expected_patch is not None:
        expected = tuple(tuple(row[:-1]) + (row[-1] + (row.id == value.target),) for row in expected)
    actual = (
        await value.reader.records.entry_read_state(value.identity.run.tenant_id, value.candidates)
        if value.reader
        else await _local_entries(value.assistants, value.identity.run.tenant_id, value.candidates)
    )
    if actual != expected:
        raise SourceError("authority_changed")
    return expected


async def _authorize(value, *, final=False):
    value.check()
    await _refresh_credentials(value)
    row = value.identity.run
    assistants = value.assistants
    restriction = assistants.catalog.restriction
    for token_id in value.identity.origin_ids:
        if restriction is None:
            raise ServiceUnavailableException(
                "Originating authority is unavailable", code="TOKEN_AUTHORITY_UNAVAILABLE"
            )
        issuer, _, subject = row.subject.partition("|")
        with SecurityContextHolder.using(
            SecurityContext(
                user_id=subject,
                attributes={
                    "iss": issuer,
                    "sub": subject,
                    "koinon_token_id": token_id,
                },
            )
        ):
            grant = await restriction.grant(row.subject)
            if grant is None or grant.tenant_id != row.tenant_id:
                raise AccessDenied("Originating authority is unavailable", code="TOKEN_UNAVAILABLE")
    await assistants.thread_identity(row.subject, row.tenant_id, row.thread_id)
    await assistants.validate_scope(row.subject, row.tenant_id, row.scope)
    memory = assistants.memory.get() if assistants.memory is not None else None
    if value.local_authority is None:
        if memory is None:
            raise ServiceUnavailableException("Memory authority is unavailable", code="MEMORY_UNAVAILABLE")
        evidence = await memory.repository.proposal_current_evidence(row.subject, row.tenant_id, (row.id,))
        await assistants.authorize_results(
            row.subject, row.tenant_id, row.id, require_memory=False, result_rows=evidence[0].results
        )
    else:
        await assistants.authorize_results(row.subject, row.tenant_id, row.id, require_memory=False)
    attachments = assistants._attachment_access()
    if attachments is not None:
        await attachments.for_run(row.subject, row.tenant_id, row.thread_id, row.id)
    write = value.command in {"propose", "confirm"}
    await value.proposals.target(row.subject, row, value.target, write=write)
    with value.proposals.origin(row, row.subject):
        await value.proposals.target(row.subject, row, value.target, write=write)
    if value.command == "propose":
        from koinon.assistants.run_sources import _identity as worker_identity

        await worker_identity(assistants, row.id, value.arguments["worker_id"])
    if value.local_authority is None:
        if memory is None:
            raise ServiceUnavailableException("Memory authority is unavailable", code="MEMORY_UNAVAILABLE")
        value.current_authority = _LocalAuthority(value, value.session)
        _current_authorities[value] = value.current_authority
        await memory.authorize(row.subject, row.tenant_id, row.id)
    if final and value.memory_recheck is not None:
        await value.memory_recheck()


async def _final_authority_clock(value):
    """Finish actual credential policy, then compare every admitted deadline at one DB clock cut."""
    row = value.identity.run
    context = SecurityContextHolder.get_context()
    caller = context.attributes.get("koinon_token_id") if context else None
    active = await value.assistants.active_results(row)
    identifiers = {item.payload.get("origin_token_id", row.access_token_id) for item in active}
    identifiers.update((caller, row.access_token_id))
    identifiers.update(value.memory_origins)
    deadlines = []
    restriction = value.assistants.catalog.restriction
    for identifier in sorted(identifiers - {None}):
        if restriction is None:
            raise ServiceUnavailableException(
                "Originating authority is unavailable", code="TOKEN_AUTHORITY_UNAVAILABLE"
            )
        issuer, _, subject = row.subject.partition("|")
        with SecurityContextHolder.using(
            SecurityContext(
                user_id=subject, attributes={"iss": issuer, "sub": subject, "koinon_token_id": identifier}
            )
        ):
            grant = await restriction.grant(row.subject)
        if grant is None or grant.tenant_id != row.tenant_id:
            raise AccessDenied("Originating authority is unavailable", code="TOKEN_UNAVAILABLE")
        # Application policy requires its expiry to cover the credential's entire lifetime.
        deadlines.append(grant.expires_at)
    now = await value.session.scalar(select(func.clock_timestamp()))
    if any(expiry <= now for expiry in deadlines):
        raise AccessDenied("This API token is no longer valid", code="TOKEN_UNAVAILABLE")
    if value.command == "propose" and (row.lease_until is None or row.lease_until <= now):
        raise ConflictException("Worker no longer owns this answer", code="RUN_LEASE_LOST")


async def _expected_identity(value):
    old = value.identity
    if not value.changed:
        return old
    payload = value.expected_payload
    fingerprint = await value.session.scalar(select(_hash(literal(payload, type_=JSON))))
    result = (value.expected_proposal, "proposal", fingerprint, payload.get("origin_token_id"))
    results = tuple(sorted((*(row for row in old.results if row[0] != value.expected_proposal), result)))
    messages = old.messages
    if value.expected_artifacts is not None:
        artifact_hash = await value.session.scalar(
            select(_hash(literal(value.expected_artifacts, type_=JSON)))
        )
        messages = tuple(
            tuple(row[:4]) + (artifact_hash,) + tuple(row[5:]) if row.id == old.run.message_id else row
            for row in messages
        )
    return replace(
        old,
        run=replace(old.run, sequence=old.run.sequence + 1),
        results=results,
        messages=messages,
        active_result_ids=tuple(sorted(set((*old.active_result_ids, value.expected_proposal)))),
    )


@asynccontextmanager
async def _fence(proposals, command, arguments, *, expected=None, expected_entries=None):
    assistants = proposals.assistants
    _no_remote_unit()
    actor, tenant = arguments.get("subject"), arguments.get("tenant_id")
    async with primary_authority(fresh=True):
        identity = await _identity(assistants, arguments["run_id"], actor, tenant)
        if command == "propose":
            from koinon.assistants.run_sources import _identity as worker_identity

            await worker_identity(assistants, identity.run.id, arguments["worker_id"])
        target = await _target(assistants, identity, arguments)
    if expected is not None and identity != expected:
        raise SourceError("authority_changed")
    row = identity.run
    reader = assistants.source_reader.get() if assistants.source_reader is not None else None
    operation, selection, candidates, state = None, None, (target,), ()
    if reader is None:
        from koinon.assistants.run_sources import _local_without_reader

        await _local_without_reader(assistants, row.id)
        async with primary_authority(fresh=True):
            state = await _local_entries(assistants, row.tenant_id, candidates)
    else:
        operation, selection = await operation_for_run(
            reader, row.subject, row.tenant_id, row.reader_source_selection
        )
        with (
            reader_source_scope(row.subject, row.tenant_id, selection.connections),
            reader_source_snapshot(row.subject, row.tenant_id, selection.snapshot()),
        ):
            async with primary_authority(fresh=True):
                descendants = (
                    await reader.records.mutation_entries(row.tenant_id, (target,))
                    if command == "confirm"
                    else ()
                )
                scope_ids = (
                    *row.scope.get("asset_ids", ()),
                    *(
                        row.scope[key]
                        for key in ("workspace_id", "project_id", "collection_id")
                        if row.scope.get(key)
                    ),
                )
                candidates = tuple(sorted(set((target, *scope_ids, *descendants))))
                state = await reader.records.entry_read_state(row.tenant_id, candidates)
            operation._remember_entries(candidates, state)
            operation = await reader._proposal_admission(
                row.subject, row.tenant_id, row.id, candidates, operation
            )
    if expected_entries is not None and state != expected_entries:
        raise SourceError("authority_changed")
    comparisons = tuple(operation._comparisons) if operation else ()
    writing = command != "get" and expected is None
    fence = (
        (operation.local_fence() if writing else operation.read_fence())
        if operation
        else primary_authority(read_only=not writing, fresh=True)
    )
    async with fence:
        if writing:
            if operation is None:
                await assistants.catalog._lock_tenant(row.tenant_id)
            await _lock(assistants, identity, tuple(item.id for item in state) if state else candidates)
        if await _identity(assistants, row.id) != identity:
            raise SourceError("authority_changed")
        value = _Admission(
            proposals, command, arguments, identity, reader, operation, target, candidates, state, comparisons
        )
        token = _current.set(value)
        _live_admissions[value] = value.binding()
        _expected_changes[value] = value.expected_change()
        try:
            await _confirm_entries(value)
            await _authorize(value)
            yield value
            await value.session.flush()
            wanted = await _expected_identity(value)
            if await _identity(assistants, row.id) != wanted:
                raise SourceError("authority_changed")
            post_entries = await _confirm_entries(value, after=True)
            if reader:
                await confirm_selection(reader, row.subject, row.tenant_id, selection, local=True)
                for comparison in value.comparisons:
                    await reader.authority._compare(row.subject, row.tenant_id, comparison)
            await _authorize(value, final=True)
            await _final_authority_clock(value)
            value.identity = wanted
            value.entry_state = post_entries
        finally:
            value.active = False
            _live_admissions.pop(value, None)
            _expected_changes.pop(value, None)
            _current_authorities.pop(value, None)
            _local_authorities.pop(value, None)
            value.memory_proof = None
            value.memory_recheck = None
            value.current_authority = None
            value.local_authority = None
            _current.reset(token)


def proposal_source_unit(method):
    parameters = signature(method)

    @wraps(method)
    async def admitted(self, *args, **kwargs):
        bound = parameters.bind(self, *args, **kwargs)
        bound.apply_defaults()
        arguments = copy.deepcopy({key: item for key, item in bound.arguments.items() if key != "self"})
        async with _fence(self, method.__name__, arguments) as admission:
            result = await method(self, **arguments)
        # Never renew the old write admission or repeat a committed mutation on output denial.
        async with _fence(
            self,
            method.__name__,
            arguments,
            expected=admission.identity,
            expected_entries=admission.entry_state,
        ):
            await owned_proposal_run(
                self.assistants,
                admission.identity.run.subject,
                admission.identity.run.tenant_id,
                arguments["run_id"],
            )
        return result

    return admitted
