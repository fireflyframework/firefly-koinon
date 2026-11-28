# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Generate standalone SDK field contracts without importing server or framework code."""

import argparse
import ast
import copy
import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCES = {
    "folder_sources": "backend/src/koinon/integrations/content_sources/mapping_v2_dtos.py",
    "recorded_evidence": "backend/src/koinon/evidence/recorded_dtos.py",
    "source_validation": "backend/src/koinon/integrations/content_sources/mapping_validation_dtos.py",
    "source_mapping": "backend/src/koinon/integrations/content_sources/mapping_dtos.py",
    "source_sync": "backend/src/koinon/integrations/content_sources/sync_dtos.py",
    "document_reads": "backend/src/koinon/knowledge/document_history/read_dtos.py",
    "provenance_reads": "backend/src/koinon/knowledge/provenance/read_dtos.py",
    "history_browse": "backend/src/koinon/assistants/history/browse_dtos.py",
    "reader_sources": "backend/src/koinon/integrations/content_sources/read_dtos.py",
    "catalog_browse": "backend/src/koinon/catalog/browse_dtos.py",
    "content_sources": "backend/src/koinon/integrations/content_sources/api_dtos.py",
    "platform_health": "backend/src/koinon/platform/dtos.py",
    "availability": "backend/src/koinon/knowledge/availability/dtos.py",
    "communications": "backend/src/koinon/communications/dtos.py",
    "communications_recovery": "backend/src/koinon/communications/recovery_dtos.py",
    "activity": "backend/src/koinon/activity/dtos.py",
    "memory": "backend/src/koinon/assistants/memory/dtos.py",
    "bulk_queries": "backend/src/koinon/knowledge/bulk_queries/dtos.py",
    "bulk": "backend/src/koinon/knowledge/bulk/dtos.py",
    "corporate_profiles": "backend/src/koinon/corporate_profiles/dtos.py",
    "organization_people": "backend/src/koinon/organization_people/dtos.py",
    "document_history": "backend/src/koinon/knowledge/document_history/dtos.py",
    "mcp_applications": "backend/src/koinon/mcp_applications/dtos.py",
    "external_file_reviews": "backend/src/koinon/knowledge/external_reviews/file_dtos.py",
    "mcp": "backend/src/koinon/mcp/dtos.py",
    "external_reviews": "backend/src/koinon/knowledge/external_reviews/dtos.py",
    "organization_branding": "backend/src/koinon/organization_branding/dtos.py",
    "organization_knowledge": "backend/src/koinon/organization_knowledge/dtos.py",
    "mode_transitions": "backend/src/koinon/organization_knowledge/transitions/dtos.py",
    "organization_chat": "backend/src/koinon/organization_chat/dtos.py",
    "authorized_applications": "backend/src/koinon/authorized_applications/dtos.py",
    "coordinates": "backend/src/koinon/knowledge/provenance/coordinate_dtos.py",
    "curated": "backend/src/koinon/knowledge/curated/dtos.py",
    "provenance": "backend/src/koinon/knowledge/provenance/dtos.py",
    "answer_release": "backend/src/koinon/answers/receipts.py",
    "product_help": "backend/src/koinon/answers/help_dtos.py",
    "answer_audit": "backend/src/koinon/assistants/audit_dtos.py",
    "indexes": "backend/src/koinon/knowledge/indexes/dtos.py",
    "identity": "backend/src/koinon/corporate_identity/dtos.py",
    "attachments": "backend/src/koinon/knowledge/attachments/dtos.py",
    "evidence": "backend/src/koinon/evidence/dtos.py",
    "exports": "backend/src/koinon/exports/dtos.py",
    "sharing": "backend/src/koinon/sharing/dtos.py",
    "proposals": "backend/src/koinon/assistants/proposal_dtos.py",
}
HEADER = (
    "# Copyright 2026 Firefly Software Foundation\n"
    "# SPDX-License-Identifier: Apache-2.0\n"
)


def render(source):
    tree = ast.parse(source.read_text())
    if source.name == "browse_dtos.py" and source.parent.name == "catalog":
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in {"CatalogEntryOutput", "MemberActor"}:
                node.id = {"CatalogEntryOutput": "CatalogEntry", "MemberActor": "AuthorSummary"}[node.id]
    if source.parent.name == "evidence":
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id == "Presentation":
                node.id = "EvidencePresentation"
            elif isinstance(node, ast.ClassDef) and node.name == "Presentation":
                node.name = "EvidencePresentation"
    declarations = []
    if source.name == "help_dtos.py":
        tool_tree = ast.parse((ROOT / "backend/src/koinon/assistants/tool_activity.py").read_text())
        declarations.extend(node for node in tool_tree.body if isinstance(node, ast.Assign)
                            and any(isinstance(target, ast.Name) and target.id == "ToolName" for target in node.targets))
    scope_dependency = None
    if source.name == "mapping_v2_dtos.py":
        scope_dependency = source.with_name("export_formats.py")
        aliases = ast.parse(scope_dependency.read_text())
        declarations.append(next(
            node for node in aliases.body if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "ProcessingMode" for target in node.targets)
        ))
    if source.name == "recorded_dtos.py":
        scope_dependency = ROOT / "backend/src/koinon/integrations/content_sources/read_dtos.py"
        helper = ast.parse(scope_dependency.read_text())
        declarations.extend(node for node in helper.body
                            if isinstance(node, ast.FunctionDef) and node.name == "validate_selections")
    if source.name == "audit_dtos.py":
        scope_dependency = ROOT / "backend/src/koinon/evidence/rlm_scope.py"
        helper = ast.parse(scope_dependency.read_text())
        declarations.extend(
            node for node in helper.body
            if (isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "RlmResourceIdentifier"
                for target in node.targets
            )) or (isinstance(node, ast.FunctionDef) and node.name == "require_rlm_scope")
        )
    if source.parent.name == "organization_branding":
        image_tree = ast.parse(source.with_name("images.py").read_text())
        limit = next(
            node for node in image_tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "MAX_DATA_URL_LENGTH" for target in node.targets)
        )
        assert isinstance(ast.literal_eval(limit.value), int)
        declarations.append(limit)
    inputs = {"StrictInput", "Input"}
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "MappingCandidate":
            continue
        if source.parent.name == "content_sources" and source.name == "read_dtos.py" and isinstance(node, ast.ClassDef) and node.name not in {
            "ReaderSourceSelection", "ReaderSelectionInput", "ReaderSelectionOutput", "ReaderReadInput", "ReaderPageInput"
        }:
            continue
        if source.parent.name == "memory" and isinstance(node, ast.ClassDef) and node.name not in {
            "MemoryValue", "MemoryTurnReference", "MemoryReceipt"
        }:
            continue
        if isinstance(node, ast.Assign) and all(
            isinstance(target, ast.Name) for target in node.targets
        ):
            declarations.append(node)
        elif isinstance(node, ast.ClassDef) and node.name not in {
            "StrictInput",
            "AttachmentHistorySummary",
            "ExternalReviewChallenge",
            "ExternalFileReviewChallenge",
            "MemoryManifest",
        }:
            bases = [ast.unparse(base) for base in node.bases]
            has_input_config = any(
                isinstance(item, ast.Assign)
                and isinstance(item.value, ast.Call)
                and any(
                    keyword.arg == "extra"
                    and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value == "forbid"
                    for keyword in item.value.keywords
                )
                for item in node.body
            )
            frozen = any(isinstance(item, ast.Assign) and isinstance(item.value, ast.Call) and any(keyword.arg == "frozen" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True for keyword in item.value.keywords) for item in node.body)
            is_input = (
                node.name == "ReaderSourceSelection"
                or
                node.name in inputs
                or node.name.endswith("Input")
                or (has_input_config and not frozen)
                or any(base in inputs for base in bases)
            )
            if is_input:
                inputs.add(node.name)
            node.bases = [
                ast.Name(
                    id="InputModel" if is_input else "ResponseModel", ctx=ast.Load()
                )
                if base in {"StrictInput", "BaseModel"} or (source.name in {"mapping_dtos.py", "sync_dtos.py", "mapping_validation_dtos.py", "mapping_v2_dtos.py"} and base in {"Input", "Output"})
                else original
                for base, original in zip(bases, node.bases, strict=True)
            ]
            if source.parent.name == "external_reviews" and (node.name.endswith("Input") or node.name == "ExternalReviewDecision"):
                node.bases = [ast.Name(id="InputModel", ctx=ast.Load())]
            if source.parent.name == "activity" and node.name == "ActivityWindow":
                node.bases = [ast.Name(id="InputModel", ctx=ast.Load())]
            if source.name == "recorded_dtos.py" and "Frozen" in bases:
                node.bases = [ast.Name(id="InputModel", ctx=ast.Load())]
            original_body = copy.deepcopy(node.body)
            node.decorator_list = []
            node.body = [
                item
                for item in node.body
                if (isinstance(item, ast.AnnAssign)
                    and isinstance(item.target, ast.Name)
                    and item.target.id != "model_config")
                or (source.parent.name == "organization_knowledge" and node.name == "KnowledgePolicyValue"
                    and isinstance(item, ast.Assign))
                or (source.parent.name in {"organization_people", "corporate_profiles"} and node.name == "Input"
                    and isinstance(item, ast.Assign))
                or (source.parent.name == "organization_chat" and node.name in {"OrganizationMemoryPolicy", "OrganizationMemoryPolicyInput"}
                    and isinstance(item, ast.Assign))
            ] or [ast.Pass()]
            preserved_validator = (
                "distinct_messages" if source.name == "recorded_dtos.py" and node.name == "RecordedMessageSelection"
                else "distinct_choices" if source.name == "recorded_dtos.py" and node.name == "RecordedShareContext"
                else "coherent_corpus_scope" if source.name == "audit_dtos.py" and node.name == "RlmToolReceipt"
                else "coherent_curated_support" if source.parent.name == "organization_knowledge"
                and node.name == "DocumentKnowledgeCapabilities" else None
            )
            if preserved_validator is not None:
                if original_body and isinstance(original_body[0], ast.Expr) and isinstance(original_body[0].value, ast.Constant):
                    node.body.insert(0, original_body[0])
                node.body.extend(value for value in original_body
                                 if isinstance(value, ast.FunctionDef) and value.name == preserved_validator)
            if source.parent.name == "corporate_profiles" and node.name == "OrganizationPresentationInput":
                original = next(value for value in ast.parse(source.read_text()).body
                                if isinstance(value, ast.ClassDef) and value.name == node.name)
                for value in original.body:
                    if isinstance(value, ast.FunctionDef) and value.name == "nonnull":
                        value.args.args[1].annotation = ast.parse("ProfilePresentationMode | None", mode="eval").body
                        value.returns = ast.Name(id="ProfilePresentationMode", ctx=ast.Load())
                        node.body.append(value)
                    elif isinstance(value, ast.FunctionDef) and value.name == "selected_mode":
                        value.returns = ast.Name(id="Self", ctx=ast.Load())
                        node.body.append(value)
            if source.parent.name == "curated" and node.name == "KnowledgeConfirmation":
                original = next(value for value in ast.parse(source.read_text()).body if isinstance(value, ast.ClassDef) and value.name == node.name)
                node.body.extend(value for value in original.body if isinstance(value, ast.FunctionDef) and value.name == "explicit")
                validator = next(value for value in node.body if isinstance(value, ast.FunctionDef))
                validator.args.args[1].annotation = ast.Name(id="object", ctx=ast.Load())
                validator.returns = ast.parse("Literal[True]", mode="eval").body
            if source.parent.name == "curated" and node.name in {"DocumentEvidence", "StructuredEvidence"}:
                original = next(value for value in ast.parse(source.read_text()).body
                                if isinstance(value, ast.ClassDef) and value.name == node.name)
                node.body.extend(value for value in original.body
                                 if isinstance(value, ast.FunctionDef) and value.name == "serialize")
            if source.parent.name == "organization_chat":
                retained = {
                    "OrganizationMemoryPolicy": "bounded_project",
                    "OrganizationChatSettingsInput": "memory_nonnull_when_present",
                }
                if node.name in retained:
                    original = next(value for value in ast.parse(source.read_text()).body
                                    if isinstance(value, ast.ClassDef) and value.name == node.name)
                    node.body.extend(value for value in original.body
                                     if isinstance(value, ast.FunctionDef) and value.name == retained[node.name])
            for item in node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.annotation, ast.Name) and item.annotation.id == "dict":
                    item.annotation = ast.parse("dict[str, JsonValue]", mode="eval").body
                if isinstance(item, ast.AnnAssign) and isinstance(item.value, ast.Call):
                    for keyword in item.value.keywords:
                        if keyword.arg == "default_factory" and isinstance(keyword.value, ast.Name) and keyword.value.id in {"list", "dict"} and isinstance(item.annotation, ast.Subscript):
                            keyword.value = copy.deepcopy(item.annotation)
            declarations.append(node)
    module = ast.fix_missing_locations(ast.Module(body=declarations, type_ignores=[]))
    names = {node.id for node in ast.walk(module) if isinstance(node, ast.Name)}
    available = {
        "collections.abc": ["Sequence"],
        "datetime": ["UTC", "datetime"],
        "decimal": ["Decimal"],
        "typing": ["Annotated", "Literal", "Self", "cast"],
        "uuid": ["UUID"],
        "pydantic": ["AwareDatetime", "ConfigDict", "Field", "JsonValue", "RootModel", "SecretStr", "StrictBool", "StrictFloat", "StrictInt", "StrictStr", "SerializerFunctionWrapHandler", "field_validator", "model_validator", "model_serializer"],
        "pydantic.json_schema": ["SkipJsonSchema"],
        "koinon_sdk._base": ["DocumentRevisionPreconditions", "InputModel", "ResponseModel"],
        "koinon_sdk.contracts": ["Role"],
    }
    declared = {node.name for node in module.body if isinstance(node, ast.ClassDef)}
    declared.update(target.id for node in module.body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name))
    names -= declared
    available["koinon_sdk.bulk"] = ["Digest", "BulkDestination"]
    available["koinon_sdk.source_mapping"] = ["MappingReviewInput", "ManualSchedule", "SourceSchedule", "ReplacementResolutionInput"]
    available["koinon_sdk.source_validation"] = ["SourceMappingValidationInput", "SourceMappingValidationItem"]
    available["koinon_sdk.source_sync"] = ["OperationInput", "SourceControlReceipt", "SourceDestinationPresentation", "SourceExistingPolicyReviewInput", "SourceMappingOperational", "SourceMappingOutput", "SourceMappingPresentation", "SourcePreviewItem", "SourceReviewRootPresentation", "SourceRunItem"]
    available["koinon_sdk.content_sources"] = ["SourceProcessingPresentation", "SourceCapabilitiesOutput"]
    available["koinon_sdk.provenance"] = ["TableSnapshotSummary"]
    available["koinon_sdk.communications"] = ["DeliveryStatus"]
    available["koinon_sdk.reader_sources"] = ["ReaderSourceSelection", "ReaderReadInput", "ReaderPageInput"]
    available["koinon_sdk.activity"] = ["ActivitySummary", "ActivityWindow"]
    available["koinon_sdk.organization_branding"] = ["BrandingValues"]
    available["koinon_sdk.evidence"] = ["ConversationIdentity", "ConversationMessage", "Frozen", "Identifier", "Revision", "SourceReference", "StoredResult"]
    available["koinon_sdk.exports"] = ["Input", "MessageSelection"]
    available["koinon_sdk.organization_knowledge"] = ["OrganizationKnowledgeSnapshot", "OrganizationKnowledgeSettingsInput"]
    available["koinon_sdk.organization_chat"] = ["OrganizationMemoryPolicy"]
    available["koinon_sdk.memory"] = ["MemoryReceipt"]
    available["koinon_sdk.answer_release"] = ["AnswerRelease"]
    available["koinon_sdk.product_help"] = ["ProductHelpContext"]
    available["koinon_sdk.models"] = ["ClarificationFrame", "UsageSummary", "CatalogEntry", "CatalogSummary", "AuthorSummary", "KnowledgeScope"]
    available["koinon_sdk.corporate_profiles"] = [
        "CorporatePresentationSummary", "CorporateProfileFieldCapability", "CorporateProfileSyncPolicy"
    ]
    if source.parent.name == "external_reviews":
        available["koinon_sdk.evidence"] = ["SourceReference"]
        available["koinon_sdk.curated"] = ["Action", "Frozen", "Identifier", "KnowledgeContent", "KnowledgeIntent", "KnowledgeDestination", "Sha256"]
    imports = "\n".join(
        "from " + key + " import " + ", ".join(name for name in values if name in names)
        for key, values in available.items()
        if any(name in names for name in values)
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    dependency_notice = (
        f"Source dependency: {scope_dependency.relative_to(ROOT)}\n"
        f"SHA256: {hashlib.sha256(scope_dependency.read_bytes()).hexdigest()}\n\n"
        if scope_dependency else ""
    )
    description = (
        '"""Generated wire fields.\n\n'
        f"Source: {source.relative_to(ROOT)}\n"
        f"SHA256: {digest}\n\n"
        + dependency_notice
        + "Server authorization and semantic validation remain authoritative.\n"
        '"""\n'
    )
    content = HEADER + description + imports + "\n\n\n" + ast.unparse(module) + "\n"
    organized = subprocess.run(
        [sys.executable, "-B", "-m", "ruff", "check", "--select", "I", "--fix", "--stdin-filename", str(ROOT / "sdk/python/src/koinon_sdk/_generated.py")],
        input=content, text=True, capture_output=True, check=True,
    ).stdout
    formatted = subprocess.run(
        [sys.executable, "-B", "-m", "ruff", "format", "--stdin-filename", str(ROOT / "sdk/python/src/koinon_sdk/_generated.py")],
        input=organized, text=True, capture_output=True, check=True,
    ).stdout
    lines = []
    for line in formatted.splitlines():
        if len(line) > 110 and line.lstrip().startswith("description="):
            indent = line[:len(line) - len(line.lstrip())]
            literal = line.strip().removeprefix("description=")
            suffix = "," if literal.endswith(",") else ""
            value = ast.literal_eval(literal.removesuffix(","))
            lines.append(indent + "description=(")
            lines.extend(indent + "    " + repr(value[index:index + 70])
                         for index in range(0, len(value), 70))
            lines.append(indent + ")" + suffix)
        else:
            lines.append(line)
    return subprocess.run(
        [sys.executable, "-B", "-m", "ruff", "format", "--stdin-filename", str(ROOT / "sdk/python/src/koinon_sdk/_generated.py")],
        input="\n".join(lines) + "\n", text=True, capture_output=True, check=True,
    ).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for name, relative in SOURCES.items():
        target = ROOT / f"sdk/python/src/koinon_sdk/{name}.py"
        content = render(ROOT / relative)
        if args.check:
            assert target.exists() and ast.dump(
                ast.parse(target.read_text())
            ) == ast.dump(ast.parse(content)), (
                f"Stale generated SDK contract: {target.relative_to(ROOT)}"
            )
        else:
            target.write_text(content)
    # Keep explicit versioned facades under the existing generation/parity gate.
    from generate_folder_clients import render as render_folder_clients
    for relative, content in render_folder_clients().items():
        target = ROOT / relative
        if args.check:
            assert target.exists() and target.read_text() == content, f"Stale folder facade: {relative}"
        else:
            target.write_text(content)


if __name__ == "__main__":
    main()
