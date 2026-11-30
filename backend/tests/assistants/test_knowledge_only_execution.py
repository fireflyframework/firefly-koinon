# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import json
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pyfly.agentic.models import ModelFactory
from test_service import assistants as assistants
from test_service import configured

from koinon.assistants.execution import AssistantExecutor
from koinon.assistants.probe import ProviderProbe
from koinon.assistants.queue import AssistantQueue
from koinon.catalog.service import CatalogService
from koinon.evidence.dtos import SourceReference
from koinon.knowledge.capture_dtos import CapturedEvidence
from koinon.knowledge.evidence_capture import NativeKnowledgeEvidence


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "raw_draft",
        "forged_id",
        "retrieved_passage",
        "forged_passage",
        "mixed",
        "forged_quote",
        "free_prose",
        "empty",
        "repaired",
        "abstained",
        "two_quotes",
        "native_abstention",
        "abstention_without_audited_parts",
        "abstention_with_unrelated_part",
        "abstention_with_factual_quote",
        "abstention_with_conflicting_answer",
        "multiple_searches",
    ],
)
async def test_real_executor_releases_only_valid_current_source_plan(assistants, monkeypatch, case):
    from koinon.knowledge.capture_dtos import NativeReadFingerprint

    service, context = assistants
    monkeypatch.setattr(
        ProviderProbe,
        "check",
        AsyncMock(
            return_value=[{"id": "connection", "status": "passed"}, {"id": "models", "status": "passed"}]
        ),
    )
    provider, agent = await configured(service)
    await service.validate_provider("issuer|admin", "north", provider["id"])
    parent = source = None
    for kind in ["workspace", "project", "collection", "source", "document"]:
        parent = await context.get_bean(CatalogService).create(
            "issuer|admin",
            "north",
            kind=kind,
            name="Controlled " + kind,
            parent_id=parent.id if parent else None,
        )
        if kind == "source":
            source = parent
    passage = (
        "Su código de validación es BRUJULA-8642.\nEl plazo de revisión de esta prueba es de siete días."
        if case == "two_quotes"
        else "The approved maintenance window is Tuesday at 09:00 UTC."
    )
    window = passage
    if case in {"retrieved_passage", "forged_passage"}:
        passage = f"Inventory is reviewed each Friday. {window}"
    reference = SourceReference(
        id="native-proof",
        asset_id=parent.id,
        source_id=source.id,
        title="Maintenance window",
        kind="document",
        chunk_id="chunk",
        quote=passage,
        used_revision="chunk-sha256:" + sha256(passage.encode()).hexdigest(),
    )
    data = {
        "hits": []
        if case == "empty"
        else [{"asset_id": parent.id, "id": "chunk", "title": "Maintenance window", "text": passage}]
    }
    capture = CapturedEvidence(data, () if case == "empty" else (reference,), True)
    if case in {"retrieved_passage", "forged_passage"}:
        retrieval = NativeReadFingerprint(
            "retrieval",
            "documents",
            "north",
            parent.workspace_id,
            parent.id,
            sha256(passage.encode()).hexdigest(),
            (source.id,),
            (),
        )
        capture = CapturedEvidence(data, (reference,), True, (retrieval,))
    malformed_abstention = case in {
        "abstention_without_audited_parts",
        "abstention_with_unrelated_part",
        "abstention_with_factual_quote",
        "abstention_with_conflicting_answer",
    }
    native_abstention = case == "native_abstention" or malformed_abstention
    if native_abstention:
        from flycanon.core.services.query.answer_release import INSUFFICIENT_EVIDENCE

        native_id = "original"
        terminal = NativeReadFingerprint(
            "rlm.document_abstention.v1",
            "documents",
            "north",
            parent.workspace_id,
            parent.id,
            "a" * 64,
            (native_id,),
            (),
            read_kind="document_extraction",
            source_version_id="source-version",
            extraction_id="view",
        )
        digest = sha256(passage.encode()).hexdigest()
        audited = SourceReference(
            id="audited-part",
            asset_id=parent.id,
            source_id=source.id,
            title=parent.name,
            kind="document",
            source_version_id=terminal.source_version_id,
            extraction_id=terminal.extraction_id,
            source_part_id="original-part",
            source_part_sha256=digest,
            recorded_page=1,
            page_basis="recorded_loader",
            used_revision=f"source-part-sha256:{digest}",
        )
        if case == "abstention_with_unrelated_part":
            audited = audited.model_copy(update={"extraction_id": "other-view"})
        if case == "abstention_with_factual_quote":
            audited = audited.model_copy(update={"quote": passage})
        sources = () if case == "abstention_without_audited_parts" else (audited,)
        answer = passage if case == "abstention_with_conflicting_answer" else INSUFFICIENT_EVIDENCE
        capture = CapturedEvidence(
            {"hits": [], "citations": [], "answer": answer}, sources, True, (terminal,)
        )
    knowledge = SimpleNamespace(search=AsyncMock(return_value=capture))
    second_passage = "The contact is Quinn Baker."
    if case == "multiple_searches":
        from dataclasses import replace

        contact = reference.model_copy(
            update={
                "id": "contact",
                "quote": second_passage,
                "chunk_id": "contact",
                "used_revision": "chunk-sha256:" + sha256(second_passage.encode()).hexdigest(),
            }
        )
        knowledge.search.side_effect = [capture, replace(capture, sources=(contact,))]
    context.container.register_instance(NativeKnowledgeEvidence, knowledge)
    thread = await service.create_thread("issuer|viewer", "north", {})
    await service.submit(
        "issuer|viewer",
        "north",
        thread["id"],
        {
            "agent_id": agent["id"],
            "message": (
                "¿Cuál es el código de validación y cuál es el plazo de revisión?"
                if case == "two_quotes"
                else "What is the approved deployment region?"
                if case == "abstained"
                else "When is the maintenance window?"
            ),
            "scope": {"asset_ids": [parent.id]},
            "client_request_id": case,
        },
    )
    queue = context.get_bean(AssistantQueue)
    run = await queue.claim("knowledge-only")

    output_attempts = 0
    search_outcomes = []
    offered_passage_ids = set()

    async def streamed(messages, info):
        nonlocal output_attempts
        returns = [
            part
            for message in messages
            for part in message.parts
            if isinstance(part, ToolReturnPart) and part.tool_name == "search_knowledge"
        ]
        if not returns:
            query = "When is the maintenance window?" if native_abstention else "maintenance window"
            yield {0: DeltaToolCall(name="search_knowledge", json_args=json.dumps({"question": query}))}
            return
        if case == "multiple_searches" and len(returns) == 1:
            yield {0: DeltaToolCall(name="search_knowledge", json_args=json.dumps({"question": "contact"}))}
            return
        # Even after successful retrieval, there is no durable or replayable draft answer.
        assert not (await service.message_repository.find_by_id(run.message_id)).text
        events = await service.run_events("issuer|viewer", "north", run.id)
        assert not any(item["type"] in {"message_delta", "openui_delta", "citation"} for item in events)
        facts = returns[-1].content.get("answer_facts", [])
        if native_abstention:
            search_outcomes.append(returns[-1].content.get("search_outcome"))
        if case == "raw_draft":
            yield "UNSUPPORTED_TRAINING_FACT: Jupiter has 999 moons."
            return
        output_attempts += 1
        selection = {"fact_id": facts[0]["id"] if facts else "missing", "quote": passage}
        plan = {"outcome": "answer", "language": "en", "quotes": [selection], "values": []}
        if case in {"retrieved_passage", "forged_passage"}:
            choices = returns[-1].content.get("document_passages", [])
            offered_passage_ids.update(item["id"] for item in choices)
            handle = next((item["id"] for item in choices if item["text"] == window), "missing")
            plan = {
                "outcome": "answer",
                "language": "en",
                "passages": [handle if case == "retrieved_passage" else "p999_unoffered"],
            }
        if case == "multiple_searches":
            previous = returns[-1].content["earlier_answer_facts"]
            plan["quotes"] = [{"fact_id": fact["id"], "quote": fact["text"]} for fact in [*previous, *facts]]
        if case == "repaired" and output_attempts == 1:
            selection["quote"] = "The window is Tuesday morning."
        if native_abstention or case in {"abstained", "empty"}:
            plan = {"outcome": "insufficient_evidence", "language": "en"}
        if case == "two_quotes":
            plan["language"] = "es"
            plan["quotes"] = (
                [{"fact_id": selection["fact_id"], "quote": passage.replace("\n", " ")}]
                if output_attempts == 1
                else [
                    {"fact_id": selection["fact_id"], "quote": sentence} for sentence in passage.split("\n")
                ]
            )
        if case == "forged_id":
            selection["fact_id"] = "forged-source"
        if case == "mixed":
            plan["quotes"].append({"fact_id": "invented", "quote": "UNSUPPORTED_TRAINING_FACT"})
        if case == "forged_quote":
            selection["quote"] = "UNSUPPORTED_TRAINING_FACT: Jupiter has 999 moons."
        if case == "free_prose":
            plan["answer"] = "UNSUPPORTED_TRAINING_FACT"
        yield {0: DeltaToolCall(name=info.output_tools[0].name, json_args=json.dumps(plan))}

    monkeypatch.setattr(
        ModelFactory, "build_with_secret", lambda self, spec, secret: FunctionModel(stream_function=streamed)
    )
    await context.get_bean(AssistantExecutor).execute(run.id, "knowledge-only")
    message = await service.message_repository.find_by_id(run.message_id)
    if malformed_abstention:
        assert message.status == "failed"
        assert message.answer_policy["code"] == "EVIDENCE_PROVENANCE_REQUIRED"
        rows = await service.results.find_all(run_id=run.id)
        assert "observation" in {row.kind for row in rows}
        assert "search" not in {row.kind for row in rows}
        assert not message.citations and not message.artifacts
        return
    assert message.status == "completed", (await service.runs.find_by_id(run.id)).error_code
    assert knowledge.search.await_count == (2 if case == "multiple_searches" else 1)
    assert "UNSUPPORTED_TRAINING_FACT" not in message.text
    assert message.answer_policy["outcome"] == (
        "grounded"
        if case in {"valid", "repaired", "two_quotes", "multiple_searches", "retrieved_passage"}
        else "refused"
    )
    if case == "retrieved_passage":
        assert window in message.text and "Inventory" not in message.text
        assert len(message.citations) == 1
        assert message.citations[0]["asset_id"] == parent.id
        assert output_attempts == 1
    elif case == "forged_passage":
        assert offered_passage_ids and "p999_unoffered" not in offered_passage_ids
        assert message.answer_policy["validation"]["errors"] == ["UNKNOWN_DOCUMENT_PASSAGE"] * 2
        assert not message.citations
    elif case == "two_quotes":
        assert all(sentence in message.text for sentence in passage.split("\n"))
        assert message.text.startswith("El conocimiento seleccionado")
    else:
        assert (passage in message.text) is (case in {"valid", "repaired", "multiple_searches"})
    if case == "multiple_searches":
        assert second_passage in message.text
    if case in {"repaired", "two_quotes"}:
        assert output_attempts == 2
        assert message.answer_policy["validation"]["repairs"] == 1
    if case in {"forged_id", "forged_quote", "mixed"}:
        assert message.answer_policy["code"] == "ANSWER_SELECTION_INVALID"
        assert message.answer_policy["validation"]["errors"]
    if case == "abstained":
        assert message.answer_policy["code"] == "MODEL_ABSTAINED"
    if case == "empty":
        assert message.answer_policy["code"] == "NO_MATCHING_EVIDENCE"
    if case == "native_abstention":
        assert search_outcomes == ["verified_insufficient_evidence"]
        assert message.answer_policy["code"] == "NO_MATCHING_EVIDENCE"
        assert message.text == (
            "I could not establish an answer from verifiable evidence in the selected knowledge. "
            "Refine the question or select another source."
        )
        assert not message.citations and not message.artifacts
        rows = await service.results.find_all(run_id=run.id)
        evidence = next(row for row in rows if row.kind == "search")
        release = next(row.payload["release"] for row in rows if row.kind == "answer_release")
        assert [ref["source_part_id"] for ref in evidence.payload["source_manifest"]["sources"]] == [
            "original-part"
        ]
        assert evidence.payload["answer_facts"]["items"] == []
        assert evidence.payload["generation_id"] == release["generation_id"]
        assert [pin["id"] for pin in release["result_pins"]] == [evidence.id]
    events = await service.run_events("issuer|viewer", "north", run.id)
    assert "".join(item["data"]["text"] for item in events if item["type"] == "message_delta") == message.text
    assert "UNSUPPORTED_TRAINING_FACT" not in str(events)
    assert (
        len([row for row in await service.results.find_all(run_id=run.id) if row.kind == "answer_release"])
        == 1
    )
