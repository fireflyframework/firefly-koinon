# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import json
import re
from folder_contract import FAMILIES

from java_codegen import ROOT, emit

root = ROOT
ops = json.loads((root / "../contract/operations.json").read_text())["operations"]
out = root / "src/main/java/org/fireflyframework/koinon/sdk/api"
models = root / "src/main/java/org/fireflyframework/koinon/sdk/model"
header = "// Copyright 2026 Firefly Software Foundation\n// SPDX-License-Identifier: Apache-2.0\n"
mapping = {}


def add(controller, group, methods):
    for key, value in methods.items():
        mapping[controller + "." + key] = (group, value)


add("CatalogReadController", "CatalogApi", {"catalog_get_read": "read"})
add("KnowledgeReadController", "DatasetsApi", {"schema_read": "readSchema"})
add("KnowledgeReadController", "KnowledgeApi", {"lineage_read": "readLineage"})
add("KnowledgeReadController", "DocumentsApi", {"document_chunks_read": "readChunks"})
add("KnowledgeReadController", "DocumentsApi", {"document_original_read": "readOriginal"})
add("DocumentHistoryReadController", "DocumentsApi", {"versions_read": "readVersions"})
add("DocumentHistoryReadController", "DocumentsApi", {"version_read": "readVersion"})
add("DocumentHistoryReadController", "DocumentsApi", {"extractions_read": "readExtractions"})
add("DocumentHistoryReadController", "DocumentsApi", {"parts_read": "readParts"})
add("DocumentHistoryReadController", "DocumentsApi", {"part_read": "readPart"})
add("DocumentHistoryReadController", "DocumentsApi", {"original_read": "readVersionOriginal"})
add("TableProvenanceReadController", "DatasetsApi", {"snapshot_read": "readTableProvenance"})
add("TableProvenanceReadController", "DatasetsApi", {"history_read": "readTableSnapshots"})
add("TableProvenanceReadController", "DatasetsApi", {"manifest_read": "readTableCoordinates"})
add("TableProvenanceReadController", "DatasetsApi", {"rows_read": "readTableCoordinateRows"})
add("TableProvenanceReadController", "DatasetsApi", {"columns_read": "readTableCoordinateColumns"})
add("CuratedKnowledgeReadController", "KnowledgeItemsApi", {"get_read": "read"})
add("CuratedKnowledgeReadController", "KnowledgeItemsApi", {"version_read": "readVersion"})
add("ExportReadController", "ExportsApi", {"get_read": "read"})
add("ExportReadController", "ExportsApi", {"download_read": "readDownload"})
add("ShareReadController", "SharesApi", {"get_read": "read"})
add("ChatHistoryReadController", "ChatApi", {"thread_read": "read"})

add("ContentConnectionsController", "ContentSourcesApi", {"list":"list", "get":"get", "disconnect":"disconnect", "sites":"sites", "drives":"drives", "children":"children"})
add("SourceCapabilitiesController", "ContentSourcesApi", {"get": "capabilities"})
add("SourceMappingController", "ContentSourcesApi", {"mappings_page": "mappings"})
add("SourceMappingController", "ContentSourcesApi", {"get": "mapping"})
add("SourceMappingController", "ContentSourcesApi", {"runs": "runs"})
add("SourceMappingController", "ContentSourcesApi", {"initial_operation": "initialOperation"})
add("SourceMappingController", "ContentSourcesApi", {"operation": "operation"})
add("SourceMappingController", "ContentSourcesApi", {"run": "run"})
add("SourceMappingController", "ContentSourcesApi", {"run_items": "runItems"})
add("SourceMappingController", "ContentSourcesApi", {"cancel": "cancelRun"})
add("SourceMappingController", "ContentSourcesApi", {"retry": "retryRun"})
add("SourceMappingController", "ContentSourcesApi", {"review": "reviewMapping"})
add("SourceMappingController", "ContentSourcesApi", {"items": "reviewItems"})
add("SourceMappingController", "ContentSourcesApi", {"review_excluded_items": "reviewExcludedItems"})
add("SourceMappingController", "ContentSourcesApi", {"excluded_items": "mappingExcludedItems"})
add("SourceMappingController", "ContentSourcesApi", {"create": "createMapping"})
add("SourceMappingController", "ContentSourcesApi", {"revise": "reviseMapping"})
add("SourceMappingController", "ContentSourcesApi", {"apply": "applyMapping"})
add("SourceMappingController", "ContentSourcesApi", {"sync": "syncMapping"})
add("SourceMappingController", "ContentSourcesApi", {"pause": "pauseMapping"})
add("SourceMappingController", "ContentSourcesApi", {"resume": "resumeMapping"})
add("SourceMappingController", "ContentSourcesApi", {"retire": "retireMapping"})
add("SourceMappingController", "ContentSourcesApi", {"replacement_preview": "replacementPreview"})

add("SourceMappingValidationController", "ContentSourcesApi", {"begin": "beginValidation"})
add("SourceMappingValidationController", "ContentSourcesApi", {"receipt": "validationReceipt"})
add("SourceMappingValidationController", "ContentSourcesApi", {"status": "validation"})
add("SourceMappingValidationController", "ContentSourcesApi", {"advance": "advanceValidation"})
add("SourceMappingValidationController", "ContentSourcesApi", {"items": "validationItems"})
add("SourceMappingValidationController", "ContentSourcesApi", {"abandon": "abandonValidation"})
add("SourceMappingValidationController", "ContentSourcesApi", {"owned": "preparations"})
add("SourceMappingValidationController", "ContentSourcesApi", {"discard": "discardPreparation"})

add("SourceReaderSelectionController", "ContentSourcesApi", {"get":"readerSelection", "replace":"replaceReaderSelection"})
add("CatalogController", "CatalogApi", {"catalog_browse":"browse"})
add("ExportController", "ExportsApi", {"browse":"browse"})


add("FileBatchController", "FileBatchesApi", {"capabilities":"capabilities", "create":"create", "list":"list",
    "get":"get", "items":"items", "content":"upload", "receipt":"receipt", "submit":"submit",
    "cancel":"cancel", "reconcile":"reconcile", "recover_original":"recoverOriginal", "processing_recovery":"processingRecovery", "recover_processing":"recoverProcessing"})
add("QueryBatchController", "QueryBatchesApi", {"capabilities":"capabilities", "create":"create", "list":"list",
    "get":"get", "items":"items", "result":"result", "cancel":"cancel", "reconcile":"reconcile"})
add("McpConnectionController", "McpApi", {"get": "connection"})
add("McpOrganizationConnectionController", "McpApi", {"get": "organizationConnection"})
add("McpOAuthClientController", "McpOAuthClientsApi", {"readiness": "readiness", "page": "list", "create": "create", "retrieve": "get", "update": "update", "rotate_secret": "rotateSecret"})
add("ExternalKnowledgeReviewController", "ExternalReviewsApi", {"stage": "stage", "get": "get", "approve": "approve", "cancel": "cancel"})
add("ExternalFileReviewController", "ExternalFileReviewsApi", {"cleanup": "cleanup", "stage": "stage", "get": "get", "chunk": "chunk", "seal": "seal", "approve": "approve", "cancel": "cancel"})
add("OrganizationChatController", "OrganizationChatApi", {"get": "get", "update": "update"})
add("BrandingDefaultsController", "BrandingDefaultsApi", {"defaults": "defaults"})
add("OrganizationBrandingController", "OrganizationBrandingApi", {"get": "get", "update": "update", "reset": "reset"})
add("WorkspaceQueryAccessController", "OrganizationKnowledgeApi", {"get": "workspaceQueryAccess", "update": "updateWorkspaceQueryAccess"})
add("OrganizationKnowledgeController", "OrganizationKnowledgeApi", {"get": "get", "update": "update"})
add("KnowledgeModeController", "KnowledgeModesApi", {"create": "create", "current": "current", "get": "get", "targets": "targets", "recoveries": "recoveries", "cancel": "cancel", "retry": "retry"})
add("CorporateProfilesController", "CorporateProfilesApi", {
    "presentation": "presentation", "update_presentation": "updatePresentation",
    "refresh_self": "refreshSelf", "refresh_person": "refreshPerson",
})
add("OrganizationPeopleController", "OrganizationPeopleApi", {
    "self": "me", "page": "list", "create": "create", "get": "get", "update": "update",
    "avatar": "avatar", "reports": "reports", "units": "units", "create_unit": "createUnit",
    "update_unit": "updateUnit", "delete_unit": "deleteUnit", "settings": "settings",
    "update_settings": "updateSettings", "mapping": "mapping", "update_mapping": "updateMapping",
})
add("DeliveryRecoveryController", "CommunicationsApi", {"delivery_recovery":"recovery", "delivery_observations":"observations", "inspect_delivery":"inspectDelivery", "recover_welcome":"recoverWelcome"})
add("CommunicationsController", "CommunicationsApi", {
    "providers":"recipientProviders", "recipients_search":"recipients", "preview":"previewInvitation", "create":"createInvitation", "page":"invitations", "revoke":"revokeInvitation", "resend":"resendInvitation", "capabilities":"capabilities", "policy":"policy", "policy_update":"updatePolicy", "deliveries":"deliveries", "delivery":"delivery", "retry":"retryDelivery",
})
add("CommunicationsController", "EmailInvitationsApi", {"inspect":"review", "accept":"accept", "decline":"decline"})
add("NotificationController", "NotificationsApi", {"page":"list", "unread_count":"unreadCount", "read":"markRead", "preferences":"preferences", "preferences_update":"updatePreferences", "preferences_preview":"previewSchedule", "email_preview":"previewEmail"})
add("PlatformController", "PlatformHealthApi", {"health": "health", "system_information": "systemInformation"})
add("ActivityController", "ActivityApi", {"personal": "personal", "administrative": "administrative"})
add("AuditController", "AuditApi", {"audit": "list"})
add("DatasetFilesController", "DatasetsApi", {"append": "appendFile"})
add(
    "CatalogController",
    "CatalogApi",
    {
        ("catalog_" + key): value
        for key, value in {
            "list": "list",
            "create": "create",
            "get": "get",
            "patch": "update",
            "archive": "archive",
            "restore": "restore",
            "delete": "delete",
        }.items()
    },
)
add("CatalogHierarchyController", "CatalogApi", {"move": "move"})
add("KnowledgeAvailabilityController", "CatalogApi", {"observe": "availability", "processing": "processing"})
add("ContextController", "PlatformApi", {"context": "context"})
add("CapabilitiesController", "PlatformApi", {"capabilities": "capabilities"})
add("JobController", "JobsApi", {"list": "list", "get": "get", "cancel": "cancel"})
add(
    "MembershipController",
    "MembersApi",
    {
        "members": "list",
        "member_create": "add",
        "member_patch": "update",
        "member_delete": "remove",
    },
)
add(
    "AgentController",
    "AgentsApi",
    {
        "agents": "list",
        "agent_create": "create",
        "agent_update": "update",
        "agent_validate": "validate",
    },
)
add(
    "MembershipController",
    "InvitationsApi",
    {
        "invitations_list": "list",
        "invitation_create": "create",
        "invitation_revoke": "revoke",
    },
)
add(
    "MembershipController",
    "InvitationAccessApi",
    {"invitation_inspect": "inspect", "invitation_redeem": "redeem"},
)
add(
    "AssistantController",
    "ChatApi",
    {
        "activities": "activities",
        "audit": "audit",
        "threads": "threads",
        "thread_create": "createThread",
        "messages": "messages",
        "submit": "submit",
        "cancel": "cancel",
        "retry": "retry",
        "events": "events",
        "result": "result",
    },
)
add("ProviderController", "ConfigurationApi", {"configuration": "get"})
add(
    "ProviderController",
    "ProvidersApi",
    {
        "provider_create": "create",
        "provider_update": "update",
        "provider_validate": "validate",
    },
)
add(
    "KnowledgeConnectionsController",
    "KnowledgeConnectionsApi",
    {
        "roles": "roles",
        "list_connections": "list",
        "create": "create",
        "update": "update",
        "get": "get",
        "delete": "remove",
    },
)
add("KnowledgeController", "SourcesApi", {"upload": "upload"})
add(
    "KnowledgeController",
    "KnowledgeApi",
    {"search": "search", "query": "query", "lineage": "lineage"},
)
add("KnowledgeController", "DatasetsApi", {"schema": "schema"})
add("DocumentHistoryController", "DocumentsApi", {"versions":"versions", "version":"version", "extractions":"extractions", "parts":"parts", "part":"part", "original":"versionOriginal"})
add("TableProvenanceController", "DatasetsApi", {"snapshot": "tableProvenance", "history": "tableSnapshots"})
add("TableCoordinateController", "DatasetsApi", {"manifest":"tableCoordinates", "cells":"tableCoordinateCells", "rows":"tableCoordinateRows", "columns":"tableCoordinateColumns"})
add("CuratedKnowledgeController", "KnowledgeIntentsApi", {"preview":"preview", "intent":"get", "confirm":"confirm", "cancel":"cancel"})
add("CuratedKnowledgeController", "KnowledgeItemsApi", {"list":"list", "get":"get", "version":"version"})
add(
    "KnowledgeController",
    "DocumentsApi",
    {"document_chunks": "chunks", "document_original": "original"},
)
add(
    "ContentController",
    "DocumentsApi",
    {"reingest_document": "reingest", "document": "replace"},
)
add(
    "ContentController",
    "DatasetsApi",
    {"reingest_table": "reingestTable", "table": "replaceTable"},
)
add(
    "ProfileController",
    "ProfileApi",
    {
        "get": "get",
        "update": "update",
        "avatar": "avatar",
        "set_avatar": "uploadAvatar",
        "delete_avatar": "deleteAvatar",
    },
)
add("ProfileController", "PeopleApi", {"people": "list", "person_avatar": "avatar"})
add("AuthorizedApplicationController", "AuthorizedApplicationsApi", {"list": "list", "detail": "get", "revoke": "revoke"})
add(
    "PersonalTokenController",
    "TokensApi",
    {"list": "list", "scopes": "scopes", "create": "create", "revoke": "revoke"},
)


add("ChatAttachmentsController", "ChatAttachmentsApi", {"capabilities":"capabilities", "upload":"upload", "list_files":"list", "get":"get", "original":"original", "chunks":"chunks", "cancel":"cancel", "retry":"retry", "delete":"remove", "knowledge":"promote"})
add("ChatHistoryController", "ChatApi", {"browse":"browse", "browse_messages":"browseMessages", "thread":"get", "patch_thread":"update", "delete_thread":"delete", "title_suggestion":"suggestTitle"})
add("ChatHistoryController", "ChatFoldersApi", {"folders":"list", "create_folder":"create", "folder":"get", "patch_folder":"update", "delete_folder":"delete"})
add("KnowledgeIndexesController", "KnowledgeIndexesApi", {"list_indexes":"list", "choices":"choices", "choice":"choice", "get":"get", "plan":"plan", "create":"create", "activate":"activate", "cancel":"cancel", "resume":"resume"})
add("CorporateIdentityController", "IdentityApi", {"list":"list", "create":"create", "get":"get", "update":"update", "test":"test", "test_status":"testStatus", "groups":"groups", "mappings":"mappings", "mapping_create":"createMapping", "mapping_update":"updateMapping", "mapping_remove":"removeMapping", "activate":"activate", "disable":"disable"})

add("ExportController", "ExportsApi", {"review":"review", "create":"create", "list":"list", "get":"get", "download":"download", "cancel":"cancel"})
add("ShareController", "SharesApi", {"browse":"browse", "review":"review", "create":"create", "list":"list", "get":"get", "revoke":"revoke"})
add("EvidenceController", "EvidenceApi", {"conversation":"conversation"})
add("EvidenceController", "EvidenceApi", {"recorded_document":"readRecordedDocument"})

add("CatalogProposalController", "ChatProposalsApi", {"get":"get", "confirm":"confirm", "cancel":"cancel"})

def camel(s):
    return re.sub(r"_([a-z])", lambda m: m[1].upper(), s)


def upper(s):
    return s[:1].upper() + s[1:]


filters = {
"SourceMappingController.review_excluded_items": "SourceReviewExcludedItemsFilter",
"SourceMappingController.excluded_items": "SourceMappingExcludedItemsFilter",
"SourceMappingValidationController.owned": "SourcePreparationsFilter",
"SourceMappingValidationController.items": "SourceValidationItemsFilter",
"SourceMappingController.mappings_page": "SourceMappingsPageFilter",
"SourceMappingController.runs": "SourceRunsFilter",
"SourceMappingController.initial_operation": "SourceInitialOperationFilter",
"SourceMappingController.operation": "SourceOperationFilter",
"SourceMappingController.run_items": "SourceRunItemsFilter",
"SourceMappingController.items": "SourceItemsFilter",
    "ContentConnectionsController.list": "SourceConnectionFilter",
    "ContentConnectionsController.sites": "SourceSiteFilter",
    "ContentConnectionsController.drives": "SourceDriveFilter",
    "ContentConnectionsController.children": "SourceFolderFilter",
    "KnowledgeModeController.targets": "KnowledgeModeTargetFilter",
    "KnowledgeModeController.recoveries": "KnowledgeModeRecoveryFilter",
    "CatalogController.catalog_archive": "CatalogLifecycleFilter",
    "CatalogController.catalog_restore": "CatalogLifecycleFilter",
    "CommunicationsController.providers":"RecipientProviderFilter",
    "CommunicationsController.recipients_search":"RecipientFilter",
    "CommunicationsController.page":"EmailInvitationFilter",
    "CommunicationsController.deliveries":"CommunicationDeliveryFilter",
    "NotificationController.page":"NotificationFilter",
    "QueryBatchController.capabilities": "QueryBatchScope",
    "QueryBatchController.list": "QueryBatchFilter",
    "QueryBatchController.items": "QueryBatchFilter",
    "FileBatchController.capabilities": "FileBatchScope",
    "FileBatchController.list": "FileBatchFilter",
    "FileBatchController.items": "FileBatchFilter",
    "CorporateProfilesController.presentation": "OrganizationScopeFilter",
    "CorporateProfilesController.update_presentation": "OrganizationScopeFilter",
    "CorporateProfilesController.refresh_self": "OrganizationScopeFilter",
    "CorporateProfilesController.refresh_person": "OrganizationScopeFilter",
    "OrganizationPeopleController.self": "OrganizationScopeFilter",
    "OrganizationPeopleController.get": "OrganizationScopeFilter",
    "OrganizationPeopleController.avatar": "OrganizationScopeFilter",
    "OrganizationPeopleController.page": "OrganizationPeopleFilter",
    "OrganizationPeopleController.reports": "OrganizationReportsFilter",
    "OrganizationPeopleController.units": "OrganizationUnitFilter",
    "OrganizationPeopleController.delete_unit": "OrganizationUnitDeleteFilter",
    "DocumentHistoryController.versions": "DocumentHistoryFilter",
    "DocumentHistoryController.extractions": "DocumentHistoryFilter",
    "DocumentHistoryController.parts": "DocumentPartFilter",
    "McpOAuthClientController.page": "McpOAuthClientFilter",
    "OrganizationChatController.get": "OrganizationChatFilter",
    "AuthorizedApplicationController.list": "AuthorizedApplicationFilter",
    "TableCoordinateController.manifest": "TableCoordinateFilter",
    "TableCoordinateController.rows": "TableCoordinatePageFilter",
    "TableCoordinateController.columns": "TableCoordinatePageFilter",
    "CuratedKnowledgeController.list": "KnowledgeItemFilter",
    "TableProvenanceController.snapshot": "TableProvenanceFilter",
    "TableProvenanceController.history": "TableSnapshotFilter",
    "ExportController.list": "ExportFilter",
    "ShareController.list": "ShareFilter",
    "ChatAttachmentsController.list_files": "AttachmentFilter",
    "ChatAttachmentsController.chunks": "AttachmentChunkFilter",
    "ChatAttachmentsController.delete": "AttachmentDeleteFilter",
    "ChatHistoryController.folders": "FolderFilter",
    "ChatHistoryController.delete_folder": "FolderDeleteFilter",
    "ChatHistoryController.delete_thread": "ThreadDeleteFilter",
    "KnowledgeIndexesController.list_indexes": "IndexFilter",
    "KnowledgeIndexesController.choices": "IndexFilter",
    "KnowledgeIndexesController.choice": "IndexScope",
    "CorporateIdentityController.list": "IdentityFilter",
    "CorporateIdentityController.groups": "IdentityGroupFilter",
    "CorporateIdentityController.mappings": "IdentityMappingFilter",
    "CorporateIdentityController.mapping_remove": "IdentityMappingDeleteFilter",
    "AuditController.audit": "AuditFilter",
    "MembershipController.members": "MembershipFilter",
    "MembershipController.invitations_list": "InvitationFilter",
    "CatalogController.catalog_list": "CatalogFilter",
    "AgentController.agents": "AgentFilter",
    "AssistantController.threads": "ThreadFilter",
    "AssistantController.activities": "ActivityFilter",
    "AssistantController.messages": "MessageFilter",
    "KnowledgeController.document_chunks": "ChunkFilter",
    "ProfileController.people": "PeopleFilter",
    "PersonalTokenController.list": "TokenFilter",
    "PersonalTokenController.scopes": "TokenScopeFilter",
    "KnowledgeController.lineage": "LineageFilter",
    "KnowledgeConnectionsController.delete": "ConnectionDeleteFilter",
}
add("FolderUpgradeController", "ContentSourcesApi", {'start': 'startFolderUpgrade', 'status': 'folderUpgradeStatus', 'items': 'folderUpgradeItems', 'cancel': 'cancelFolderUpgrade', 'renew': 'renewFolderUpgrade', 'review': 'reviewFolderUpgrade', 'apply': 'applyFolderUpgrade'})
filters["FolderUpgradeController.items"] = "SourceItemsFilter"

for folder, legacy in FAMILIES.items():
    for operation, (group, method) in list(mapping.items()):
        if operation.startswith(legacy + "."):
            mapping[folder + operation[len(legacy):]] = (group, "folder" + method[0].upper() + method[1:])
    for operation, filter_name in list(filters.items()):
        if operation.startswith(legacy + "."):
            filters[folder + operation[len(legacy):]] = filter_name

groups = {}
manifest = {}
filter_defs = {}
for op in ops:
    queries = [p for p in op["parameters"] if p["location"] == "query"]
    if not queries:
        continue
    name = filters.get(op["operation"], "WorkspaceFilter")
    filter_defs[name] = queries
for name, queries in filter_defs.items():
    fields = []
    for p in queries:
        wire = p["name"]
        kind = (
            "Integer"
            if "int" in p["annotation"]
            else "Boolean"
            if "bool" in p["annotation"]
            else "String"
        )
        kind = {
            ("MembershipFilter", "role"): "MembershipRole",
            ("MembershipFilter", "scope"): "MembershipScope",
            ("InvitationFilter", "status"): "InvitationStatus",
            ("IndexFilter", "domain"): "KnowledgeDomain",
            ("IndexScope", "domain"): "KnowledgeDomain",
            ("McpOAuthClientFilter", "status"): "McpOAuthClientStatus",
            ("McpOAuthClientFilter", "sort"): "McpOAuthClientSort",
            ("McpOAuthClientFilter", "order"): "McpOAuthClientOrder",
        }.get((name, wire), kind)
        fields.append((wire, camel(wire), kind, p.get("required", False)))
    body = (
        header
        + "package org.fireflyframework.koinon.sdk.model;\nimport org.fireflyframework.koinon.sdk.RequestOptions;\nimport java.util.Objects;\npublic record "
        + name
        + "("
        + ",".join(t + " " + n for _, n, t, _ in fields)
        + ") {\n"
    )
    body += (
        "public static "
        + name
        + " empty(){return new "
        + name
        + "("
        + ",".join("null" for _ in fields)
        + ");}\n"
    )
    if name == "CatalogFilter":
        previous = [field for field in fields if field[0] not in {"format", "tag"}]
        body += (
            "public CatalogFilter("
            + ",".join(t + " " + n for _, n, t, _ in previous)
            + "){this("
            + ",".join("null" if wire in {"format", "tag"} else n for wire, n, _, _ in fields)
            + ");}\n"
        )
    for wire, n, t, required in fields:
        body += (
            "public "
            + name
            + " with"
            + upper(n)
            + "("
            + t
            + " value){return new "
            + name
            + "("
            + ",".join("value" if n == n2 else n2 for _, n2, _, _ in fields)
            + ");}\n"
        )
    body += "public RequestOptions applyTo(RequestOptions options){\n"
    for wire, n, t, required in fields:
        encoded = (
            n + ".value()"
            if t in {"MembershipRole", "MembershipScope", "InvitationStatus", "KnowledgeDomain", "McpOAuthClientStatus", "McpOAuthClientSort", "McpOAuthClientOrder"}
            else "String.valueOf(" + n + ")"
        )
        if required:
            body += (
                "Objects.requireNonNull("
                + n
                + ","
                + json.dumps(wire + " is required")
                + ");\n"
            )
        body += (
            "if("
            + n
            + "!=null)options=options.query("
            + json.dumps(wire)
            + ","
            + encoded
            + ");\n"
        )
    body += "return options;}\n}\n"
    emit(models / (name + ".java"), body)


def rtype(op):
    s = op.get("response_schema")
    if s is None or s in ["None", "NoneType", "void"]:
        return "Void"
    if s.startswith("Page["):
        return s.replace("[", "<").replace("]", ">")
    if op["operation"] == "AssistantController.events":
        return "EventStream<StreamEvent>"
    if s in ["BinaryContent", "BinaryDownload"]:
        return "BinaryResponse"
    return s


for op in ops:
    group, method = mapping[op["operation"]]
    groups.setdefault(group, []).append((op, method))
    manifest[op["operation"]] = (
        "client."
        + group.removesuffix("Api")[:1].lower()
        + group.removesuffix("Api")[1:]
        + "."
        + method
    )
group_scopes = {group: all("{tenant_id}" in operation["path"] for operation, _ in entries)
                for group, entries in groups.items()}
for group, operations in groups.items():
    scoped = group_scopes[group]
    body = (
        header
        + "package org.fireflyframework.koinon.sdk.api;\nimport org.fireflyframework.koinon.sdk.*;\nimport org.fireflyframework.koinon.sdk.internal.Transport;\nimport org.fireflyframework.koinon.sdk.model.*;\nimport java.nio.file.Path;\nimport java.util.*;\nimport java.util.concurrent.CompletableFuture;\npublic final class "
        + group
        + " {\nprivate final Transport transport; private final String prefix;\n"
    )
    body += (
        "public "
        + group
        + "(Transport transport"
        + (",String tenantId" if scoped else "")
        + "){this.transport=Objects.requireNonNull(transport);this.prefix="
        + ('"/tenants/"+Transport.id(tenantId)' if scoped else '""')
        + ";}\n"
    )
    for op, method in operations:
        result = rtype(op)
        path = op["path"].removeprefix("/api/v1").removeprefix("/api/v2")
        if scoped:
            path = path.replace("/tenants/{tenant_id}", "")
        params = []
        integer_paths = {p["name"] for p in op["parameters"] if p["location"] == "path" and "int" in p["annotation"]}
        path_expr = "prefix+"
        pieces = re.split(r"(\{\w+\})", path)
        path_expr += "+".join(
            "Transport.id(" + ("String.valueOf(" + camel(p[1:-1]) + ")" if p[1:-1] in integer_paths else camel(p[1:-1])) + ")"
            if p.startswith("{")
            else json.dumps(p)
            for p in pieces
            if p
        )
        for p in op["parameters"]:
            if p["location"] == "path" and (p["name"] != "tenant_id" or not scoped):
                params.append(("Long" if p["name"] in integer_paths else "String", camel(p["name"])))
        request = op.get("request_schema")
        queries = [p for p in op["parameters"] if p["location"] == "query"]
        filtername = filters.get(op["operation"], "WorkspaceFilter")
        if request:
            params.append((request, "input"))
        if queries:
            params.append((filtername, "filter"))
        if op["operation"].startswith("ContentController."):
            params.append(("String", "expectedRevision"))
        if any(header.startswith("Idempotency-Key") for header in op.get("headers", [])):
            params.append(("String", "idempotencyKey"))
        params.append(("RequestOptions", "options"))
        decl = ",".join(t + " " + n for t, n in params)
        args = ",".join(n for _, n in params)
        setup = "Objects.requireNonNull(options);"
        for integer in integer_paths:
            setup += "Objects.requireNonNull(" + camel(integer) + ");"
        if any(header.startswith("Idempotency-Key") for header in op.get("headers", [])):
            setup += "options=options.idempotencyKey(Objects.requireNonNull(idempotencyKey));"
        if queries:
            setup += "options=Objects.requireNonNull(filter).applyTo(options);"
        if request:
            setup += "Objects.requireNonNull(input);"
        if op["operation"].startswith("ContentController."):
            setup += (
                "options=options.ifMatch(ApiSupport.precondition(expectedRevision));"
            )
        typ = (
            "transport.pageType(" + result[5:-1] + ".class)"
            if result.startswith("Page<")
            else "transport.type(" + result + ".class)"
        )
        binary = result == "BinaryResponse"
        stream = result.startswith("EventStream")
        encoding = op.get("encoding", "")

        def call(
            async_,
            stream=stream,
            path_expr=path_expr,
            binary=binary,
            op=op,
            encoding=encoding,
            request=request,
            typ=typ,
        ):
            suffix = "Async" if async_ else ""
            if stream:
                return "transport.stream(" + path_expr + ",options,StreamEvent.class)"
            if binary:
                return (
                    "transport.binary"
                    + suffix
                    + "("
                    + json.dumps(op["method"])
                    + ","
                    + path_expr
                    + (",input" if request else "")
                    + ",options)"
                )
            if encoding == "multipart/form-data":
                fields = (
                    "ApiSupport.uploadFields(input)"
                    if request == "SourceUpload"
                    else "ApiSupport.replacementFields(input)"
                    if request == "DocumentReplacement"
                    else "Map.of()"
                )
                return (
                    "transport.multipart"
                    + suffix
                    + "("
                    + json.dumps(op["method"])
                    + ","
                    + path_expr
                    + ',input.file(),"file",input.mediaType(),'
                    + fields
                    + ",options,"
                    + typ
                    + ")"
                )
            if request == "BulkFileUpload":
                return ("transport.bytes" + suffix + "(" + json.dumps(op["method"]) + "," + path_expr
                    + ',input.content(),"application/octet-stream",options,' + typ + ")")
            if request == "AvatarUpload":
                return (
                    "transport.bytes"
                    + suffix
                    + "("
                    + json.dumps(op["method"])
                    + ","
                    + path_expr
                    + ",input.content(),input.mediaType().value(),options,"
                    + typ
                    + ")"
                )
            return (
                ("transport.atApiVersion(2).json" if op["path"].startswith("/api/v2/") else "transport.json")
                + suffix
                + "("
                + json.dumps(op["method"])
                + ","
                + path_expr
                + ","
                + ("input" if request else "null")
                + ",options,"
                + typ
                + ")"
            )

        for async_ in [False] if stream else [False, True]:
            suffix = "Async" if async_ else ""
            ret = "CompletableFuture<" + result + ">" if async_ else result
            body += (
                "public "
                + ret
                + " "
                + method
                + suffix
                + "("
                + decl
                + "){"
                + setup
                + "return "
                + call(async_)
                + ";}\n"
            )
            body += (
                "public "
                + ret
                + " "
                + method
                + suffix
                + "("
                + ",".join(t + " " + n for t, n in params[:-1])
                + "){return "
                + method
                + suffix
                + "("
                + ",".join([n for _, n in params[:-1]] + ["RequestOptions.defaults()"])
                + ");}\n"
            )
            if op["operation"] in {"CatalogController.catalog_archive", "CatalogController.catalog_restore"}:
                old_params = [(t, n) for t, n in params if n != "filter"]
                body += (
                    "public " + ret + " " + method + suffix + "("
                    + ",".join(t + " " + n for t, n in old_params)
                    + "){return " + method + suffix + "("
                    + ",".join(n if n != "filter" else filtername + ".empty()" for _, n in params)
                    + ");}\n"
                )
            if queries and not any(p.get("required") for p in queries):
                reduced = [(t, n) for t, n in params if n not in ["filter", "options"]]
                body += (
                    "public "
                    + ret
                    + " "
                    + method
                    + suffix
                    + "("
                    + ",".join(t + " " + n for t, n in reduced)
                    + "){return "
                    + method
                    + suffix
                    + "("
                    + ",".join(
                        n if n != "filter" else filtername + ".empty()"
                        for _, n in params[:-1]
                    )
                    + ",RequestOptions.defaults());}\n"
                )
        if request == "BulkFileUpload":
            file_params = [("BulkFilePath" if t == "BulkFileUpload" else t, n) for t, n in params]
            for async_ in [False, True]:
                suffix = "Async" if async_ else ""
                ret = "CompletableFuture<" + result + ">" if async_ else result
                name = method + "Path" + suffix
                body += (
                    "public " + ret + " " + name + "("
                    + ",".join(t + " " + n for t, n in file_params)
                    + "){" + setup + "return transport.file" + suffix + "("
                    + json.dumps(op["method"]) + "," + path_expr + ",input,options," + typ + ");}\n"
                )
                body += (
                    "public " + ret + " " + name + "("
                    + ",".join(t + " " + n for t, n in file_params[:-1])
                    + "){return " + name + "("
                    + ",".join([n for _, n in file_params[:-1]] + ["RequestOptions.defaults()"])
                    + ");}\n"
                )
        if binary:
            dp = params[:-1] + [
                ("Path", "target"),
                ("long", "maxBytes"),
                ("RequestOptions", "options"),
            ]
            for async_ in [False, True]:
                suffix = "Async" if async_ else ""
                ret = "CompletableFuture<FileDownload>" if async_ else "FileDownload"
                name = (
                    "downloadOriginal"
                    if method == "original"
                    else "download" + upper(method)
                )
                body += (
                    "public "
                    + ret
                    + " "
                    + name
                    + suffix
                    + "("
                    + ",".join(t + " " + n for t, n in dp)
                    + "){"
                    + setup
                    + "return transport.download"
                    + suffix
                    + '(' + json.dumps(op["method"]) + ','
                    + path_expr
                    + (",input" if request else "")
                    + ",target,maxBytes,options);}\n"
                )
    body += "}\n"
    emit(out / (group + ".java"), body)
emit(
    root / "src/test/resources/canonical-methods.json",
    json.dumps(manifest, indent=2) + "\n",
)
print(
    "Wrote", len(groups), "API groups and", len(manifest), "canonical method mappings"
)
