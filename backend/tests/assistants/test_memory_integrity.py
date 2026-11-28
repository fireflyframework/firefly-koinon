# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Trusted capture retains the original memory manifest and result-pin checks."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from koinon.assistants.memory.dtos import MemoryDependency, MemoryManifest, MemoryResultPin
from koinon.assistants.memory.entities import ChatMemoryManifest
from koinon.assistants.memory.mappers import digest
from koinon.catalog.errors import AccessDenied
from koinon.organization_chat.dtos import OrganizationMemoryPolicy


@pytest.fixture
def retained_memory():
    now = datetime(2026, 11, 13, tzinfo=UTC)
    result = SimpleNamespace(
        id="remembered-result",
        run_id="earlier-run",
        kind="query",
        payload={"asset_ids": [], "data": {"text": "Café\n漢字", "amount": -0.0, "flag": True}},
    )
    dependency = MemoryDependency(
        run_id=result.run_id,
        generation_id="earlier-generation",
        thread_id="earlier-thread",
        conversation_title="Private remembered title",
        user_created_at=now,
        user_message_id="earlier-user",
        user_sha256="1" * 64,
        answer_message_id="earlier-answer",
        answer_sha256="2" * 64,
        scope_sha256=digest({}),
        attachment_sha256=digest([]),
        result_pins=(
            MemoryResultPin(id=result.id, sha256=digest({"kind": result.kind, "payload": result.payload})),
        ),
    )
    value = MemoryManifest(
        generation_id="generation",
        run_id="run",
        tenant_id="tenant",
        subject="issuer|owner",
        thread_id="thread",
        mode="current_thread",
        scope_sha256=digest({}),
        organization_policy_revision=0,
        effective_policy=OrganizationMemoryPolicy(),
        turns=(dependency,),
        dependencies=(dependency,),
        input_sha256="3" * 64,
        authority_sha256="4" * 64,
        created_at=now,
    )
    body = value.model_dump(mode="json")
    row = ChatMemoryManifest(
        id="manifest",
        generation_id=value.generation_id,
        run_id=value.run_id,
        tenant_id=value.tenant_id,
        subject=value.subject,
        thread_id=value.thread_id,
        folder_id=value.folder_id,
        policy_version=1,
        start_sequence=1,
        scope_sha256=value.scope_sha256,
        manifest_json=body,
        manifest_sha256=digest(body),
        created_at=now,
    )
    return row, result, value


def verify(row, rows, **overrides):
    from koinon.assistants.memory.integrity import verify_recorded_memory_integrity

    return verify_recorded_memory_integrity(
        row,
        tuple(rows),
        **{
            "generation_id": "generation",
            "owner": "issuer|owner",
            "tenant_id": "tenant",
            "run_id": "run",
            "thread_id": "thread",
            **overrides,
        },
    )


def test_capture_preserves_original_unicode_numeric_pin_and_manifest(retained_memory):
    row, result, value = retained_memory
    captured = verify(row, (result,))
    assert captured.manifest == value
    assert captured.state == "manifest_present"
    assert captured.manifest_sha256 == row.manifest_sha256


def test_capture_rejects_manifest_body_change_with_original_hash(retained_memory):
    row, result, _ = retained_memory
    row.manifest_json = {**row.manifest_json, "origin_token_id": "substituted"}
    with pytest.raises(AccessDenied, match="memory"):
        verify(row, (result,))


@pytest.mark.parametrize(
    "field,value",
    [
        ("owner", "issuer|other"),
        ("tenant_id", "other"),
        ("run_id", "other"),
        ("thread_id", "other"),
        ("generation_id", "other"),
    ],
)
def test_capture_rejects_foreign_parent_identity(retained_memory, field, value):
    row, result, _ = retained_memory
    with pytest.raises(AccessDenied):
        verify(row, (result,), **{field: value})


@pytest.mark.parametrize("mutation", ["missing", "payload", "run", "kind", "extra", "duplicate"])
def test_capture_requires_exact_original_dependency_pin_set(retained_memory, mutation):
    row, result, _ = retained_memory
    rows = [result]
    if mutation == "missing":
        rows = []
    elif mutation == "payload":
        result.payload = {"data": "changed retained bytes"}
    elif mutation in {"run", "kind"}:
        setattr(result, "run_id" if mutation == "run" else "kind", "foreign")
    elif mutation == "extra":
        rows.append(SimpleNamespace(id="unexpected", run_id=result.run_id, kind="query", payload={}))
    else:
        rows.append(SimpleNamespace(**vars(result)))
    with pytest.raises(AccessDenied):
        verify(row, rows)


def test_capture_records_absence_separately_from_generation_free():
    absent = verify(None, ())
    free = verify(None, (), generation_id=None)
    assert absent.state == "manifest_absent"
    assert free.state == "generation_free"
    assert absent.manifest is None and free.manifest is None


def test_absence_cannot_hide_provided_dependency_content(retained_memory):
    _, result, _ = retained_memory
    with pytest.raises(AccessDenied):
        verify(None, (result,))


def material_row(tag, *fields):
    return (tag, *fields, *((None,) * (20 - len(fields))))


def test_origin_partition_preserves_original_rows_and_ignores_foreign_material(retained_memory):
    from koinon.assistants.memory.authority_mappers import partition_material
    from koinon.assistants.memory.mappers import material_digest

    _, _, value = retained_memory
    value = value.model_copy(update={"asset_ids": ("asset",)})
    expected = (
        material_row("deployment", "deployed"),
        material_row("membership", "member", "tenant", "issuer|owner"),
        material_row("target_origin", "run", None, "{}"),
        material_row("entry", "asset", "tenant", "workspace", None, "workspace", "document"),
        material_row("entry", "workspace", "tenant", "workspace", None, None, "workspace"),
        material_row("result", "remembered-result", "earlier-run", "query", '{"data":"Café"}', None),
    )
    excluded = (
        material_row("target_origin", "other-run", None, "{}"),
        material_row("entry", "foreign", "tenant", "foreign", None, None, "workspace"),
        material_row("result", "foreign-result", "foreign-run", "query", "{}", None),
        material_row("caller/token", "caller-only"),
    )
    stamp = partition_material((*expected, *excluded), (value,))[value.generation_id]
    assert stamp.origin_sha256 == material_digest(expected)
    assert stamp.caller_sha256 != stamp.origin_sha256


@pytest.mark.parametrize("ancestry", ["missing", "cycle", "foreign", "overflow"])
def test_origin_partition_rejects_incomplete_ancestry(retained_memory, ancestry):
    from koinon.assistants.memory.authority_mappers import partition_material

    _, _, value = retained_memory
    value = value.model_copy(update={"asset_ids": ("asset",)})
    rows = [material_row("entry", "asset", "tenant", "workspace", None, "parent", "document")]
    if ancestry == "cycle":
        rows.append(material_row("entry", "parent", "tenant", "workspace", None, "asset", "collection"))
    elif ancestry == "foreign":
        rows.append(material_row("entry", "parent", "other-tenant", "workspace", None, None, "workspace"))
    elif ancestry == "overflow":
        rows.extend(
            material_row(
                "entry",
                "parent" if i == 0 else f"parent-{i}",
                "tenant",
                "workspace",
                None,
                f"parent-{i + 1}" if i < 17 else None,
                "collection",
            )
            for i in range(18)
        )
    with pytest.raises(AccessDenied, match="ancestry"):
        partition_material(rows, (value,))


def observed_capture(row, result, value):
    from koinon.answers.release_proof_dtos import MemoryIntegrityCapture

    ref = value.dependencies[0]
    safe = value.model_dump(
        mode="json", exclude={"turns", "dependencies", "input_sha256", "private_context", "created_at"}
    )
    safe.update(
        id=row.id,
        start_sequence=row.start_sequence,
        manifest_sha256=row.manifest_sha256,
        native_sha256="a" * 64,
        has_turns=True,
    )
    dependency = ref.model_dump(
        mode="json", exclude={"conversation_title", "user_created_at", "availability"}
    )
    dependency.update(
        ordinal=0,
        native_sha256="b" * 64,
        result_pins=[
            {
                "id": result.id,
                "run_id": result.run_id,
                "kind": result.kind,
                "sha256": ref.result_pins[0].sha256,
                "native_sha256": "c" * 64,
            }
        ],
    )
    return MemoryIntegrityCapture.model_validate(
        {
            "release_id": "release",
            "answer_state_sha256": "d" * 64,
            "state": "manifest_present",
            "manifest": safe,
            "dependencies": [dependency],
            "turns": [0],
            "native_state_sha256": "e" * 64,
        }
    )


def test_safe_capture_projection_matches_verified_original_without_private_titles(retained_memory):
    from koinon.assistants.memory.integrity import validate_capture_projection

    row, result, value = retained_memory
    capture = observed_capture(row, result, value)
    actual = validate_capture_projection(capture, verify(row, (result,)), row, (result,))
    assert actual.manifest.manifest_sha256 == row.manifest_sha256
    assert "Private remembered title" not in actual.model_dump_json()


@pytest.mark.parametrize("mutation", ["manifest", "scope_null", "pin", "dependency", "turn"])
def test_safe_projection_cannot_substitute_original_memory_identity(retained_memory, mutation):
    from koinon.assistants.memory.integrity import validate_capture_projection

    row, result, value = retained_memory
    capture = observed_capture(row, result, value)
    raw = capture.model_dump(mode="json", exclude_unset=True)
    if mutation == "manifest":
        raw["manifest"]["origin_token_id"] = "different-origin"
    elif mutation == "scope_null":
        raw["manifest"]["knowledge_scope"]["asset_ids"] = None
    elif mutation == "pin":
        raw["dependencies"][0]["result_pins"][0]["sha256"] = "f" * 64
    elif mutation == "dependency":
        raw["dependencies"][0]["answer_message_id"] = "different-answer"
    else:
        raw["turns"] = []
        raw["manifest"]["has_turns"] = False
    changed = type(capture).model_validate(raw)
    with pytest.raises(AccessDenied):
        validate_capture_projection(changed, verify(row, (result,)), row, (result,))


def release_capture(capture, row):
    from koinon.answers.release_proof_dtos import ReleaseProofCapture, ReleaseProofHeader

    return ReleaseProofCapture(
        header=ReleaseProofHeader(
            release_result_id=capture.release_id,
            tenant_id=row.tenant_id,
            thread_id=row.thread_id,
            owner_subject=row.subject,
            run_id=row.run_id,
            message_id="message",
            user_message_id="question",
            generation_id=row.generation_id,
            generation_start_sequence=row.start_sequence,
            generation_created_at=row.created_at,
            reset_sequence=0,
            publication_sequence=2,
            policy_version="knowledge-only-v1",
            outcome="refused",
            canonical_seal_sha256="a" * 64,
            release_native_sha256="b" * 64,
            message_native_sha256="c" * 64,
            selection_native_sha256="d" * 64,
            active_selector_sha256="e" * 64,
            pin_count=0,
            source_count=0,
            provenance_complete=True,
        ),
        pins=(),
        sources=(),
        state_sha256=capture.answer_state_sha256,
    )


def live_claim():
    from koinon.answers.release_proof_dtos import ReleaseProjectionClaim

    return ReleaseProjectionClaim(
        job_id="job",
        claim_token="claim",
        revision=1,
        tenant_id="tenant",
        claim_until=datetime.now(UTC) + timedelta(minutes=1),
    )


@pytest.mark.parametrize("mutation", ["unchanged", "material", "native"])
async def test_origin_translation_requires_original_digest_and_stable_native_capture(
    retained_memory, mutation
):
    from sqlalchemy.ext.asyncio import AsyncSession

    from koinon.answers.release_backfill import MaintenanceUnit
    from koinon.answers.release_proof_dtos import MemoryOriginCapture
    from koinon.answers.release_proofs import _memory_verification_scope
    from koinon.assistants.memory.integrity import (
        OriginalOriginVerification,
        _consume_verified_memory_capture,
        verify_memory_capture,
    )
    from koinon.assistants.memory.mappers import material_digest

    row, result, value = retained_memory
    original_rows = (material_row("deployment", "original-deployment"),)
    value = value.model_copy(update={"authority_sha256": material_digest(original_rows)})
    row.manifest_json = value.model_dump(mode="json")
    row.manifest_sha256 = digest(row.manifest_json)
    capture = observed_capture(row, result, value)
    origin = MemoryOriginCapture(
        generation_id=value.generation_id,
        manifest_sha256=row.manifest_sha256,
        original_authority_sha256=value.authority_sha256,
        native_material_sha256="a" * 64,
    )
    current_rows = (
        (material_row("deployment", "changed-deployment"),) if mutation == "material" else original_rows
    )
    after = origin.model_copy(update={"native_material_sha256": "b" * 64}) if mutation == "native" else origin
    async with (
        AsyncSession() as session,
        session.begin(),
        _memory_verification_scope(
            session, release_capture(capture, row), maintenance=(MaintenanceUnit(session), live_claim())
        ) as permit,
    ):
        verified = verify_memory_capture(
            permit,
            capture,
            row,
            (result,),
            capture,
            origin=OriginalOriginVerification(origin, current_rows, after),
        )
        receipt, translated, attachments, issuer = _consume_verified_memory_capture(verified, session)
        assert receipt == capture and attachments == () and issuer is permit
        assert translated == (origin if mutation == "unchanged" else None)


@pytest.fixture
def attachment_links(retained_memory):
    from dataclasses import asdict

    from koinon.knowledge.attachments.mappers import snapshot
    from koinon.knowledge.attachments.ports import AttachmentRef

    _, _, value = retained_memory
    refs = tuple(
        AttachmentRef(
            id=f"file-{i}",
            tenant_id=value.tenant_id,
            subject=value.subject,
            thread_id=value.dependencies[0].thread_id,
            sha256=str(i + 1) * 64,
            revision=1,
            filename=f"Private name {i}.txt",
            media_type="text/plain",
            kind="document",
            size_bytes=10,
            expires_at=datetime(2027, 1, 1, tzinfo=UTC),
        )
        for i in range(2)
    )
    dependency = value.dependencies[0].model_copy(
        update={"attachment_sha256": digest([asdict(ref) for ref in refs])}
    )
    links = tuple(
        SimpleNamespace(
            run_id=dependency.run_id,
            message_id=dependency.user_message_id,
            ordinal=i,
            attachment_id=ref.id,
            tenant_id=ref.tenant_id,
            subject=ref.subject,
            thread_id=ref.thread_id,
            sha256=ref.sha256,
            revision=ref.revision,
            snapshot=snapshot(ref),
        )
        for i, ref in enumerate(refs)
    )
    return value, dependency, links, refs


def test_original_attachment_translation_requires_exact_ordered_snapshot(attachment_links):
    from koinon.assistants.memory.integrity import verified_attachment_links

    value, dependency, links, refs = attachment_links
    assert verified_attachment_links(value, dependency, links) == refs
    empty = dependency.model_copy(update={"attachment_sha256": digest([])})
    assert verified_attachment_links(value, empty, ()) == ()
    assert verified_attachment_links(value, dependency, ()) is None


@pytest.mark.parametrize("mutation", ["filename", "missing", "extra", "order", "content", "revision"])
def test_changed_attachment_snapshot_cannot_rebaseline_original_digest(attachment_links, mutation):
    from koinon.assistants.memory.integrity import verified_attachment_links

    value, dependency, links, _ = attachment_links
    if mutation == "missing":
        links = links[:1]
    elif mutation == "extra":
        added = SimpleNamespace(
            **{
                **vars(links[1]),
                "attachment_id": "extra",
                "ordinal": 2,
                "snapshot": {**links[1].snapshot, "id": "extra"},
            }
        )
        links = (*links, added)
    elif mutation == "order":
        links = tuple(
            SimpleNamespace(**{**vars(link), "ordinal": i}) for i, link in enumerate(reversed(links))
        )
    elif mutation == "filename":
        links[0].snapshot = {**links[0].snapshot, "filename": "Renamed private file.txt"}
    elif mutation == "content":
        links[0].sha256 = "f" * 64
        links[0].snapshot = {**links[0].snapshot, "sha256": links[0].sha256}
    else:
        links[0].revision += 1
        links[0].snapshot = {**links[0].snapshot, "revision": links[0].revision}
    assert verified_attachment_links(value, dependency, links) is None


@pytest.mark.parametrize("field,value", [("run_id", "foreign"), ("subject", "foreign"), ("ordinal", 4)])
def test_original_attachment_translation_rejects_foreign_or_incomplete_link_identity(
    attachment_links, field, value
):
    from koinon.assistants.memory.integrity import verified_attachment_links

    owner, dependency, links, _ = attachment_links
    setattr(links[0], field, value)
    with pytest.raises(AccessDenied):
        verified_attachment_links(owner, dependency, links)


@pytest.mark.parametrize("mutation", ["unchanged", "filename", "native", "foreign"])
async def test_live_capture_keeps_attachment_translation_separate_from_intact_memory(
    retained_memory, attachment_links, mutation
):
    from contextlib import nullcontext

    from sqlalchemy.ext.asyncio import AsyncSession

    from koinon.answers.release_backfill import MaintenanceUnit
    from koinon.answers.release_proof_dtos import MemoryAttachmentCapture, MemoryAttachmentIdentity
    from koinon.answers.release_proofs import _memory_verification_scope
    from koinon.assistants.memory.integrity import (
        OriginalAttachmentVerification,
        _consume_verified_memory_capture,
        verify_memory_capture,
    )

    row, result, _ = retained_memory
    value, dependency, links, refs = attachment_links
    value = value.model_copy(update={"dependencies": (dependency,), "turns": (dependency,)})
    row.manifest_json = value.model_dump(mode="json")
    row.manifest_sha256 = digest(row.manifest_json)
    capture = observed_capture(row, result, value)
    identities = tuple(
        MemoryAttachmentIdentity(
            **{
                key: getattr(link, key)
                for key in (
                    "run_id",
                    "attachment_id",
                    "message_id",
                    "tenant_id",
                    "subject",
                    "thread_id",
                    "ordinal",
                    "sha256",
                    "revision",
                )
            },
            **{key: getattr(ref, key) for key in ("media_type", "kind", "size_bytes", "expires_at")},
            filename_native_sha256="a" * 64,
            native_sha256="b" * 64,
        )
        for link, ref in zip(links, refs, strict=True)
    )
    group = MemoryAttachmentCapture(
        generation_id=value.generation_id,
        dependency_run_id=dependency.run_id,
        original_attachment_sha256=dependency.attachment_sha256,
        native_snapshot_sha256="c" * 64,
        links=identities,
    )
    after = group
    if mutation == "filename":
        links[0].snapshot = {**links[0].snapshot, "filename": "changed.txt"}
    elif mutation == "native":
        after = group.model_copy(update={"native_snapshot_sha256": "d" * 64})
    elif mutation == "foreign":
        group = group.model_copy(
            update={"links": (identities[0].model_copy(update={"subject": "other"}), identities[1])}
        )
        after = group
    with pytest.raises(AccessDenied) if mutation == "foreign" else nullcontext():
        async with (
            AsyncSession() as session,
            session.begin(),
            _memory_verification_scope(
                session, release_capture(capture, row), maintenance=(MaintenanceUnit(session), live_claim())
            ) as permit,
        ):
            arguments = (OriginalAttachmentVerification(group, links, after),)
            verified = verify_memory_capture(permit, capture, row, (result,), capture, attachments=arguments)
            original, origin, attachments, issued = _consume_verified_memory_capture(verified, session)
            assert original == capture and origin is None and issued is permit
            assert attachments == ((group,) if mutation == "unchanged" else ())


async def test_verified_capture_is_exact_task_bound_one_use_and_disposable(retained_memory):
    import asyncio
    from dataclasses import replace

    from sqlalchemy.ext.asyncio import AsyncSession

    from koinon.answers.release_backfill import MaintenanceUnit
    from koinon.answers.release_proofs import _memory_verification_scope
    from koinon.assistants.memory.integrity import (
        _consume_verified_memory_capture,
        discard_verified_memory_capture,
        verify_memory_capture,
    )

    row, result, value = retained_memory
    capture = observed_capture(row, result, value)
    async with (
        AsyncSession() as session,
        session.begin(),
        _memory_verification_scope(
            session, release_capture(capture, row), maintenance=(MaintenanceUnit(session), live_claim())
        ) as permit,
    ):
        verified = verify_memory_capture(permit, capture, row, (result,), capture)
        with pytest.raises(AccessDenied):
            _consume_verified_memory_capture(replace(verified), session)

        async def borrowed():
            discard_verified_memory_capture(verified)
            with pytest.raises(AccessDenied):
                _consume_verified_memory_capture(verified, session)

        await asyncio.create_task(borrowed())
        assert _consume_verified_memory_capture(verified, session) == (capture, None, (), permit)
        with pytest.raises(AccessDenied):
            _consume_verified_memory_capture(verified, session)
        discard_verified_memory_capture(verified)


@pytest.mark.parametrize("mutation", ["manifest", "pin", "native", "seal", "discard", "rollback"])
async def test_live_verifier_rejects_mutated_original_or_expired_capture(retained_memory, mutation):
    from sqlalchemy.ext.asyncio import AsyncSession

    from koinon.answers.release_backfill import MaintenanceUnit
    from koinon.answers.release_proofs import PublicationRejected, _memory_verification_scope
    from koinon.assistants.memory.integrity import (
        _consume_verified_memory_capture,
        discard_verified_memory_capture,
        verify_memory_capture,
    )

    row, result, value = retained_memory
    capture = observed_capture(row, result, value)
    async with AsyncSession() as session, session.begin():
        with pytest.raises((AccessDenied, PublicationRejected)):
            async with _memory_verification_scope(
                session, release_capture(capture, row), maintenance=(MaintenanceUnit(session), live_claim())
            ) as permit:
                after = capture
                if mutation == "manifest":
                    row.manifest_json = {**row.manifest_json, "origin_token_id": "substituted"}
                elif mutation == "pin":
                    result.payload = {"data": "substituted"}
                elif mutation == "native":
                    after = capture.model_copy(update={"native_state_sha256": "f" * 64})
                verified = verify_memory_capture(permit, capture, row, (result,), after)
                try:
                    if mutation == "seal":
                        object.__setattr__(
                            verified, "capture", capture.model_copy(update={"release_id": "other"})
                        )
                    elif mutation == "discard":
                        discard_verified_memory_capture(verified)
                    elif mutation == "rollback":
                        await session.rollback()
                    _consume_verified_memory_capture(verified, session)
                finally:
                    discard_verified_memory_capture(verified)
