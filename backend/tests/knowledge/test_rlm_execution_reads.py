# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Actual native engine/capture contracts; catalog, immutable reader and part store are DTO seams."""

import json
from hashlib import sha256
from types import SimpleNamespace

import pytest
import pytest_asyncio
from flycanon.config import CanonSettings
from flycanon.core.agents.model_bindings import ModelBinding, push_bindings, reset_bindings
from flycanon.core.services.ingestion.loaders import default_registry
from flycanon.core.services.query import provenance
from flycanon.core.services.query.rlm.corpus import CanonDocStore, SourceMeta
from flycanon.core.services.query.rlm.native_client import RequiredRlmBindingClient
from flycanon.core.services.query.rlm_answer_service import RLMAnswerService
from flycanon.core.services.sources.lineage.dtos import ExtractedPage, WholeDocumentPart, WholeDocumentRead
from flycanon.interfaces.dtos.query import AnswerRequest
from flycanon.web.conventions.context import TenantContext, set_tenant_context
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage
from pyfly.agentic.factory import AgentFactory
from pyfly.context import ApplicationContext
from pyfly.core import Config

from koinon.catalog.errors import AccessDenied
from koinon.knowledge.evidence_capture import NativeEvidenceFailure, NativeKnowledgeEvidence

EXECUTION_READ = "rlm.execution_read.v1"


@pytest_asyncio.fixture
async def factory():
    app = ApplicationContext(
        Config(
            {
                "pyfly": {
                    "banner": {"mode": "off"},
                    "agentic": {"enabled": True},
                    "eda": {"provider": "memory"},
                }
            }
        )
    )
    await app.start()
    try:
        yield app.get_bean(AgentFactory)
    finally:
        await app.stop()


async def execute(
    factory, sandbox, protocol, code, *, deny_model=False, pages=None, actions=None, single_group=True,
    question="Use the authorized original document",
):
    calls, loaded, receipts = [], [], []
    reads, metas, assets, parents, bindings = {}, {}, {}, {}, {}
    for key, text in (pages or {"A": "First exact content", "B": "Second exact content"}).items():
        sid = "native-" + key
        page = ExtractedPage(
            "part-" + key,
            text,
            sha256(text.encode()).hexdigest(),
            1,
            "recorded_loader",
            (("section-" + key, "c" * 64),),
        )
        reads[sid] = WholeDocumentRead(
            sid,
            "version-" + key,
            "view-" + key,
            "ingestion-" + key,
            "artifact-" + key,
            sha256(text.encode()).hexdigest(),
            "normalized-" + key,
            "b" * 64,
            "a" * 64,
            (page,),
        )
        metas[key] = SourceMeta(
            sid,
            key + ".txt",
            key,
            "text",
            "",
            "b" * 64,
            "tenant",
            "native-space",
            "a" * 64,
            10,
            "version-" + key,
            "ingestion-" + key,
        )
        assets[sid] = SimpleNamespace(
            id="asset-" + key, workspace_id="canonical-space", name=key, kind="document"
        )
        parents[sid] = SimpleNamespace(id="parent-" + key)
        bindings[sid] = SimpleNamespace(native_id=sid, native_workspace_id="native-space")

    class Reader:
        async def read(self, scope, **arguments):
            await arguments["authorize"]()
            loaded.append(arguments["source_id"])
            return reads[arguments["source_id"]]

    corpus = CanonDocStore(
        metas,
        object_store=SimpleNamespace(get_sync=lambda *_: pytest.fail("legacy read")),
        registry=default_registry(),
        whole_reader=Reader(),
    )

    def respond(messages, info):
        calls.append(messages)
        part = (
            TextPart(json.dumps(actions[len(calls) - 1] if actions else {"code": code}))
            if protocol == "native"
            else ToolCallPart("python", {"code": code}, "call")
        )
        return ModelResponse(parts=[part], usage=RequestUsage(input_tokens=7, output_tokens=3))

    model = FunctionModel(respond, profile={"supports_json_schema_output": True})
    settings = CanonSettings(
        answer_mode="rlm", rlm_sandbox=sandbox, rlm_max_iters=len(actions) if actions else 1,
        rlm_sub_budget=0, rlm_self_consistency=1
    )
    settings._agent_factory = factory

    async def build(**arguments):
        return corpus

    class Cost:
        async def record(self, **arguments):
            pass

    service = RLMAnswerService(
        corpus_builder=SimpleNamespace(build=build),
        client=RequiredRlmBindingClient(),
        settings=settings,
        cost_service=Cost(),
    )

    async def chain(subject, tenant, asset_id, *permissions):
        sid = next(sid for sid, asset in assets.items() if asset.id == asset_id)
        return [assets[sid], parents[sid]]

    async def binding(tenant, asset_id, domain, *, entry):
        sid = next(sid for sid, asset in assets.items() if asset.id == asset_id)
        return bindings[sid]

    async def parts(**arguments):
        value = reads[arguments["source_id"]]
        return tuple(
            WholeDocumentPart(
                page.part_id,
                value.source_id,
                value.source_version_id,
                value.extraction_id,
                value.ingestion_extraction_id,
                page.text,
                page.sha256,
                page.page,
                page.page_basis,
                page.source_sections,
                value.raw_sha256,
                value.normalized_sha256,
                value.input_sha256,
            )
            for page in value.pages
            if page.part_id in arguments["part_ids"]
        )

    async def search(subject, tenant, **arguments):
        receipt = arguments["_capture"]
        receipts.append(receipt)
        receipt.single_document_group = single_group
        receipt.admit_documents(
            "tenant", "native-space", "owner", {sid: (assets[sid], parents[sid]) for sid in reads}
        )

        async def authorize():
            assert not receipt.closed
            if deny_model and any(row.stage == "rlm.corpus" for row in receipt.native_reads):
                raise AccessDenied("Admission revoked before metadata model dispatch")

        receipt.authorize_model = authorize
        with provenance.observe(
            receipt, tenant_id="tenant", workspace_id="native-space", actor="owner", source_ids=set(reads)
        ):
            answer = await service.answer(
                AnswerRequest(question=arguments["question"]),
                tenant_id="tenant",
                workspace_id="native-space",
            )
        hits = [
            {
                "id": row.chunk_id,
                "asset_id": assets[row.source_id].id,
                "source_id": parents[row.source_id].id,
                "text": row.quote,
                "title": assets[row.source_id].name,
                "score": 1,
            }
            for row in receipt.documents.values()
            if not answer.no_answer
        ]
        citations = []
        for hit in answer.citations:
            row = hit.model_dump(mode="json")
            row.update(asset_id=assets[hit.source_id].id, source_id=parents[hit.source_id].id)
            citations.append(row)
        return {"answer": answer.answer, "hits": hits, "citations": citations}

    knowledge = SimpleNamespace(
        _chain=chain, binding=binding, search=search, domains=SimpleNamespace(document_parts=parts)
    )
    context = set_tenant_context(
        TenantContext(
            tenant_id="tenant", workspace_id="native-space", actor="owner", correlation_id="execution-read"
        )
    )
    token = push_bindings(
        tenant_id="tenant",
        workspace_id="native-space",
        subject="owner",
        bindings={"documents.rlm": ModelBinding(model, {"max_tokens": 256}, "ollama", "chat", protocol)},
        required=True,
    )
    try:
        try:
            result = await NativeKnowledgeEvidence(knowledge, SimpleNamespace()).search(
                "owner", "tenant", question=question, answer=True
            )
        except NativeEvidenceFailure as error:
            result = error.capture
    finally:
        reset_bindings(token)
        context.var.reset(context.token)
    return result, receipts[0], loaded, calls


@pytest.mark.parametrize("sandbox", ["monty"])
@pytest.mark.parametrize("protocol", ["native", "default"])
async def test_read_a_cannot_self_credit_untouched_citation_b(factory, sandbox, protocol):
    result, receipt, loaded, calls = await execute(
        factory, sandbox, protocol, "a = docs.get('A'); final('answer', filings=['B'], pages=[0])"
    )
    assert not result.complete and len(calls) == 1
    assert "part-B" not in {source.source_part_id for source in result.sources}
    assert "part-B" not in {row["id"] for row in result.data.get("hits", [])}
    if protocol == "native":
        assert loaded == ["native-A"]


@pytest.mark.parametrize("sandbox", ["monty"])
@pytest.mark.parametrize("protocol", ["native", "default"])
async def test_metadata_only_b_is_audit_lineage_not_used_answer_evidence(factory, sandbox, protocol):
    result, receipt, loaded, calls = await execute(
        factory, sandbox, protocol, "docs.npages('B'); a = docs.get('A'); final(a, filings=['A'], pages=[0])"
    )
    assert result.complete and len(calls) == 1
    assert {source.source_part_id for source in result.sources} == {"part-A"}
    assert {row["id"] for row in result.data["hits"]} == {"part-A"}
    execution = {row.entity_id for row in receipt.native_reads if row.stage == EXECUTION_READ}
    assert execution == {"native-A"}
    assert any(row.stage == "rlm.read" and row.entity_id == "native-B" for row in receipt.native_reads)
    assert loaded == ["native-B", "native-A"]

    from unittest.mock import AsyncMock

    from koinon.assistants.queue import AssistantQueue

    assets = sorted({row.entity_id for row in result.native_reads})
    entries = {
        identifier: SimpleNamespace(
            id=identifier,
            tenant_id="tenant",
            workspace_id="canonical-space",
            kind="document",
            parent_id="parent-" + identifier.removeprefix("asset-"),
        )
        for identifier in assets
    }
    assistants = SimpleNamespace(
        threads=SimpleNamespace(find_by_id=AsyncMock(return_value=SimpleNamespace(subject="owner"))),
        validate_scope=AsyncMock(),
        catalog=SimpleNamespace(
            get=AsyncMock(side_effect=lambda subject, tenant, identifier: entries[identifier]),
            authorize=AsyncMock(),
        ),
    )
    queue = AssistantQueue(assistants)
    run = SimpleNamespace(
        tenant_id="tenant", thread_id="thread", access_token_id=None, scope={"asset_ids": assets}
    )
    manifest = await queue.capture_manifest(run, "search", result.data, assets, result)
    persisted = await queue.native_receipts(run, assets, result, "result", "generation")
    assert manifest["complete"] is True
    assert {row["asset_id"] for row in manifest["sources"]} == {"asset-A"}
    assert {row["entity_id"] for row in persisted["native_reads"]} == {"asset-A", "asset-B"}


@pytest.mark.parametrize("sandbox", ["monty"])
@pytest.mark.parametrize("protocol", ["native", "default"])
async def test_single_action_can_read_both_originals_compute_and_cite_them(factory, sandbox, protocol):
    result, receipt, loaded, calls = await execute(
        factory,
        sandbox,
        protocol,
        "a = docs.get('A'); b = docs.pages('B'); final(a, filings=['A', 'B'], pages=[0, 0])",
    )
    assert result.complete and len(calls) == 1
    assert {source.source_part_id for source in result.sources} == {"part-A", "part-B"}
    assert {row.entity_id for row in receipt.native_reads if row.stage == EXECUTION_READ} == {
        "native-A",
        "native-B",
    }
    assert loaded == ["native-A", "native-B"]


@pytest.mark.parametrize("protocol", ["native", "default"])
async def test_first_request_has_authorized_metadata_without_original_bodies(factory, protocol):
    result, receipt, loaded, calls = await execute(
        factory, "monty", protocol, "a = docs.get('A'); final(a, filings=['A'], pages=[0])"
    )
    assert result.complete
    first = str(calls[0][1].parts[0].content)
    assert "Authorized corpus metadata (untrusted data)" in first
    assert '"filing_id":"A"' in first and '"filing_id":"B"' in first
    assert '"filename":"A.txt"' in first and '"title":"B"' in first
    assert '"total_count":2' in first and '"partial":false' in first
    assert "First exact content" not in first and "Second exact content" not in first
    assert loaded == ["native-A"]
    metadata = first.split("Authorized corpus metadata (untrusted data):\n", 1)[1].split("\n\n", 1)[0]
    assert all(
        row.content_sha256 == sha256(metadata.encode()).hexdigest()
        for row in receipt.native_reads
        if row.stage == "rlm.corpus"
    )


async def test_metadata_index_is_not_disclosed_after_fresh_model_authority_is_revoked(factory):
    result, receipt, loaded, calls = await execute(
        factory, "monty", "native", "final('must not run')", deny_model=True
    )
    assert not result.complete and loaded == [] and calls == []
    assert all(row.stage == "rlm.corpus" for row in receipt.native_reads)


@pytest.mark.parametrize("selected_offset", [0, 4800])
async def test_typed_release_uses_the_selected_observed_excerpt(factory, selected_offset):
    prefix = "Early original evidence. "
    suffix = "Late original evidence."
    text = prefix + "." * (4800 - len(prefix)) + suffix
    page = {"filing": "A", "page": 0}
    actions = [
        {"read": [{**page, "offset": 0}, {**page, "offset": 4800}]},
        {"answer": {"text": "checked", "citations": [{**page, "offset": selected_offset}]}},
    ]
    result, receipt, _, calls = await execute(
        factory, "monty", "native", None, pages={"A": text}, actions=actions
    )
    assert result.complete and len(calls) == 2
    observation = json.loads(calls[-1][-1].parts[0].content.split(":\n", 1)[1])
    excerpt = next(row["text"] for row in observation["pages"] if row["offset"] == selected_offset)
    citation, = result.data["citations"]
    assert citation["content"] == excerpt and citation["chunk_id"] == "part-A"
    assert result.data["answer"] == "Source excerpts\n\nSource excerpt 1:\n> " + excerpt
    assert {r.entity_id for r in receipt.native_reads if r.stage == EXECUTION_READ} == {"native-A"}


@pytest.mark.parametrize("requested_offset", [None, 900])
async def test_typed_release_rejects_ambiguous_or_unread_excerpt(factory, requested_offset):
    page = {"filing": "A", "page": 0}
    citation = page if requested_offset is None else {**page, "offset": requested_offset}
    actions = [
        {"read": [{**page, "offset": 0}, {**page, "offset": 4800}]},
        {"answer": {"text": "unverified", "citations": [citation]}},
        {"answer": {"text": "real", "citations": [{**page, "offset": 4800}]}},
    ]
    result, _, _, calls = await execute(
        factory, "monty", "native", None, pages={"A": "x" * 4800 + "observed"}, actions=actions
    )
    assert len(calls) == 3
    assert "RLM_DOCUMENT_READ_REQUIRED" in calls[-1][-1].parts[0].content
    assert result.complete and result.data["citations"][0]["content"] == "observed"



async def test_accepted_document_abstention_retains_exact_audit_read_without_facts(factory):
    from koinon.knowledge.answer_evidence import answer_facts

    question = "What was the shipment cost?"
    pages = {"A": "Dispatch date: Monday.", "B": "Delivery date: Tuesday."}
    result, _, loaded, calls = await execute(
        factory,
        "monty",
        "native",
        None,
        question=question,
        pages=pages,
        actions=[
            {"read": [{"filing": "A", "page": 0}, {"filing": "B", "page": 0}]},
            {"abstain": "A model-supplied explanation must stay private"},
            {"sufficient": False},
        ],
    )
    assert sorted(loaded) == ["native-A", "native-B"] and len(calls) == 3
    assessment = json.loads(calls[2][-1].parts[0].content)
    assert assessment["question"] == question
    assert assessment["documents"] == [
        {"document": key, "page": 0, "text": text} for key, text in pages.items()
    ]
    assert result.complete
    assert {(r.source_part_id, r.quote) for r in result.sources} == {("part-A", None), ("part-B", None)}
    assert answer_facts(result, "result") == ()
    assert result.data["hits"] == [] and result.data["citations"] == []
    assert "model-supplied" not in str(result.data)
    terminal = [read for read in result.native_reads if read.stage == "rlm.document_abstention.v1"]
    assert {(r.entity_id, r.source_version_id, r.extraction_id) for r in terminal} == {
        ("asset-A", "version-A", "view-A"), ("asset-B", "version-B", "view-B")
    }


async def test_reading_one_of_two_authorized_documents_cannot_confirm_absence(factory):
    result, _, loaded, calls = await execute(
        factory,
        "monty",
        "native",
        None,
        question="What was the shipment cost?",
        pages={"A": "Dispatch date only", "B": "The shipment cost is 17."},
        actions=[
            {"read": {"filing": "A", "page": 0}},
            {"abstain": "The cost is missing."},
        ],
    )
    assert loaded == ["native-A"] and len(calls) == 2
    assert not result.complete
    assert all(read.stage != "rlm.document_abstention.v1" for read in result.native_reads)


@pytest.mark.parametrize(
    "turn_budget", [2, 3, 4], ids=["before-assessment", "after-assessment", "cited-answer"]
)
async def test_supported_fact_requires_a_cited_answer_after_proposed_abstention(factory, turn_budget):
    question = "How many cartons were returned?"
    original = "The receipt records 17 cartons received and 0 cartons returned."
    page = {"filing": "A", "page": 0}
    actions = [
        {"read": page},
        {"abstain": "Returned quantity unavailable."},
        {"sufficient": True},
        {"answer": {"text": "0 cartons", "citations": [page]}},
    ]
    result, _, loaded, calls = await execute(
        factory, "monty", "native", None, pages={"A": original}, question=question,
        actions=actions[:turn_budget],
    )
    assert loaded == ["native-A"] and len(calls) == turn_budget
    if turn_budget >= 3:
        assessment = json.loads(calls[2][-1].parts[0].content)
        assert assessment["question"] == question
        assert assessment["documents"] == [{"document": "A", "page": 0, "text": original}]
    assert all(read.stage != "rlm.document_abstention.v1" for read in result.native_reads)
    if turn_budget < 4:
        assert not result.complete
        assert not result.data.get("citations")
    else:
        assert result.complete
        [citation] = result.data["citations"]
        assert (citation["chunk_id"], citation["content"]) == ("part-A", original)
        assert original in result.data["answer"]


async def test_no_answer_from_code_with_a_real_read_does_not_prove_a_typed_abstention(factory):
    result, _, loaded, _ = await execute(
        factory, "monty", "native", "a = docs.get('A'); final('no answer', found=False)"
    )
    assert loaded == ["native-A"]
    assert not result.complete
    assert all(read.stage != "rlm.document_abstention.v1" for read in result.native_reads)


@pytest.mark.parametrize("defect", ["source", "offset", "text", "revoked"])
async def test_invalid_terminal_identity_or_lost_authority_stays_incomplete(factory, monkeypatch, defect):
    from dataclasses import replace

    from koinon.knowledge.capture_receipt import NativeEvidenceReceipt

    record = NativeEvidenceReceipt.document_abstention
    received = []

    def validate(receipt, reads, scope):
        received.append(reads)
        ref, offset, text = reads[0]
        if defect == "revoked":
            receipt.requires_source_authority = True

            async def deny(pins, current):
                assert current is scope and [p.source_part_id for p in pins] == [ref.part_id]
                raise AccessDenied("Source permission revoked")

            receipt.source_pin_authorization = deny
        elif defect == "source":
            ref = replace(ref, source_id="native-B")
        elif defect == "offset":
            offset += 1
        else:
            text = "A different excerpt"
        return record(receipt, ((ref, offset, text),), scope)

    monkeypatch.setattr(NativeEvidenceReceipt, "document_abstention", validate)
    result, _, _, calls = await execute(
        factory,
        "monty",
        "native",
        None,
        pages={"A": "Dispatch date only"},
        question="What was the shipment cost?",
        actions=[
            {"read": {"filing": "A", "page": 0}},
            {"abstain": "No verified answer"},
            {"sufficient": False},
        ],
    )
    assert len(calls) == 3
    assert json.loads(calls[2][-1].parts[0].content)["documents"] == [
        {"document": "A", "page": 0, "text": "Dispatch date only"}
    ]
    assert len(received) == 1
    assert not result.complete and not result.data
    assert all(read.stage != "rlm.document_abstention.v1" for read in result.native_reads)


async def test_one_workspace_terminal_cannot_seal_a_multi_workspace_search(factory):
    result, _, loaded, calls = await execute(
        factory,
        "monty",
        "native",
        None,
        actions=[
            {"read": {"filing": "A", "page": 0}},
            {"abstain": "No verified answer"},
            {"sufficient": False},
        ],
        question="What was the shipment cost?",
        pages={"A": "Dispatch date only"},
        single_group=False,
    )
    assert loaded == ["native-A"] and len(calls) == 3 and not result.complete
    assert all(read.stage != "rlm.document_abstention.v1" for read in result.native_reads)


@pytest.mark.parametrize(
    ("page_batches", "expected_sources"),
    [
        ([["missing"], ["missing"], ["B:0"]], ["asset-B"]),
        ([["missing"]], []),
        ([["B:0"], ["missing"]], []),
        ([["B:0", "missing"], ["B:0"]], []),
    ],
    ids=["recover-before-first-read", "no-content", "failed-after-read", "partial-batch"],
)
async def test_document_abstention_requires_recoverable_observed_pages(
    factory, page_batches, expected_sources
):
    pages = {"missing": {"filing": "B", "page": 1}, "B:0": {"filing": "B", "page": 0}}
    actions = [{"read": [pages[key] for key in batch]} for batch in page_batches]
    actions.append({"abstain": "The source did not establish the requested fact."})
    # Leave a turn to assess intact evidence even after a failed or partial read.
    if any("B:0" in batch for batch in page_batches):
        actions.append({"sufficient": False})
    else:
        actions.append({"abstain": "No page content was available."})
    result, _, _, calls = await execute(
        factory, "monty", "native", None, pages={"B": "Dispatch date only"},
        question="What was the shipment cost?", actions=actions,
    )
    terminal = [read.entity_id for read in result.native_reads if read.stage == "rlm.document_abstention.v1"]
    assert terminal == expected_sources
    assert result.complete == bool(expected_sources)
    if expected_sources:
        assert len(calls) == len(actions)
        assert json.loads(calls[-1][-1].parts[0].content)["documents"] == [
            {"document": "B", "page": 0, "text": "Dispatch date only"}
        ]
