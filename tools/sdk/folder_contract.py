# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Explicit versioned source mappings and inherited controller route discovery."""

import ast

FAMILIES = {
    "FolderMappingController": "SourceMappingController",
    "FolderMappingValidationController": "SourceMappingValidationController",
    "FolderCapabilitiesController": "SourceCapabilitiesController",
}
TYPES = {
    "SourceCapabilitiesOutput": "FolderCapabilitiesOutput",
    "SourceMappingPage": "FolderMappingPage",
    "SourceMappingOutput": "VersionedMappingOutput",
    "SourceOperationReceipt": "FolderOperationReceipt",
    "SourcePolicyOperationOutput": "FolderPolicyOperationOutput",
    "SourcePolicyReviewInput": "FolderPolicyReviewInput",
    "SourceExistingPolicyReviewInput": "VersionedExistingPolicyReviewInput",
    "SourceReviewPage": "FolderReviewPage",
    "SourceRunItemPage": "FolderRunItemPage",
    "SourceMappingValidationInput": "VersionedMappingValidationInput",
    "SourceMappingValidationItemPage": "FolderValidationItemPage",
}


def folder_rows(rows):
    result = []
    for row in rows.splitlines():
        if not row.strip():
            continue
        operation, py, ts, request, response = row.split("|")
        owner, method = operation.split(".")
        for folder, legacy in FAMILIES.items():
            if owner != legacy:
                continue
            ts_method = ts.split(".")[-1]
            result.append(
                "|".join(
                    (
                        folder + "." + method,
                        "folder_" + py,
                        "contentSources.folder" + ts_method[0].upper() + ts_method[1:],
                        TYPES.get(request, request),
                        TYPES.get(response, response),
                    )
                )
            )
    return "\n".join(result)


def routed_methods(cls, path, classes):
    """Match controller inheritance, retaining each method's declaring source."""
    methods = {}
    if cls.name in FAMILIES and FAMILIES[cls.name] in classes:
        parent, parent_path = classes[FAMILIES[cls.name]]
        methods.update(routed_methods(parent, parent_path, classes))
    for node in cls.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            methods[node.name] = (node, path, cls.name)
    return methods
