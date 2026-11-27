#!/usr/bin/env python3
# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Preserve history callers after regenerating optional pagination arguments."""

from __future__ import annotations

import argparse
import ast
from pathlib import Path


def preserve_python(root: Path) -> None:
    for tier in ("", "agent_"):
        for kind in ("dimensions", "metrics"):
            path = root / "flyquery_sdk/api" / f"{tier}semantic_{kind}_api.py"
            source = path.read_text()
            lines = source.splitlines(keepends=True)
            methods = [
                node
                for node in ast.walk(ast.parse(source))
                if isinstance(node, ast.AsyncFunctionDef)
                and node.name in {"history", "history_with_http_info", "history_without_preload_content"}
            ]
            if len(methods) != 3:
                raise ValueError(f"Expected three history methods in {path}")
            for node in reversed(methods):
                if node.args.kwonlyargs:
                    continue
                start, end = node.lineno - 1, node.body[0].lineno - 1
                signature = "".join(lines[start:end])
                parameters = (
                    "        limit: Optional[StrictInt] = None,\n"
                    "        offset: Optional[StrictInt] = None,\n"
                )
                if signature.count(parameters) != 1:
                    raise ValueError(f"Unexpected pagination signature in {path}")
                signature = signature.replace(parameters, "")
                signature = signature.replace("    ) ->", "        *,\n" + parameters + "    ) ->")
                lines[start:end] = signature.splitlines(keepends=True)
            source = "".join(lines)
            for name in ("limit", "offset"):
                generated = (
                    f"        if {name} is not None:\n            \n"
                    f"            _query_params.append(('{name}', {name}))\n            \n"
                )
                clean = (
                    f"        if {name} is not None:\n"
                    f"            _query_params.append(('{name}', {name}))\n\n"
                )
                source = source.replace(generated, clean)
            path.write_text(source)
    preserve_python_model(root)


def preserve_python_model(root: Path) -> None:
    path = root / "flyquery_sdk/models/semantic_version_read.py"
    source = path.read_text()
    if "    def parent_id(" in source:
        return
    source = source.replace(
        "from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr",
        "from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StrictInt, StrictStr",
    )
    aliases = []
    for current, previous, field_type in (
        ("metric_id", "parent_id", "UUID"),
        ("version_number", "version", "StrictInt"),
    ):
        declaration = f"    {current}: {field_type}\n"
        if source.count(declaration) != 1:
            raise ValueError(f"Missing canonical response field {current} in {path}")
        source = source.replace(
            declaration,
            f"    {current}: {field_type} = Field(\n"
            f'        validation_alias=AliasChoices("{current}", "{previous}")\n'
            "    )\n",
        )
        source = source.replace(f'obj.get("{current}")', f'obj.get("{current}", obj.get("{previous}"))')
        aliases.append(
            f"    @property\n    def {previous}(self) -> {field_type}:\n"
            f'        """Compatibility accessor for {current}."""\n'
            f"        return self.{current}\n\n"
            f"    @{previous}.setter\n"
            f"    def {previous}(self, value: {field_type}) -> None:\n"
            f"        self.{current} = value\n\n"
        )
    source = source.replace("    def to_str(self)", "".join(aliases) + "    def to_str(self)")
    path.write_text(source)


def preserve_java(root: Path) -> None:
    for tier in ("", "Agent"):
        for kind, identifier in (("Dimensions", "dimensionId"), ("Metrics", "metricId")):
            path = root / "src/main/java/com/firefly/flyquery/api" / f"{tier}Semantic{kind}Api.java"
            source = path.read_text()
            arguments = [f"@jakarta.annotation.Nonnull String {identifier}"]
            names = [identifier]
            headers = ("xAgentToken",) if tier else ("xTenantId", "xWorkspaceId")
            arguments.extend(f"@jakarta.annotation.Nonnull String {header}" for header in headers)
            names.extend(headers)
            arguments.append("@jakarta.annotation.Nullable UUID xCorrelationId")
            names.append("xCorrelationId")
            for method, result in (
                ("history", "Mono<PaginatedSemanticVersionRead>"),
                ("historyWithHttpInfo", "Mono<ResponseEntity<PaginatedSemanticVersionRead>>"),
                ("historyWithResponseSpec", "ResponseSpec"),
            ):
                signature = f"    public {result} {method}({', '.join(arguments)})"
                if signature in source:
                    continue
                paginated = (
                    f"    public {result} {method}({', '.join(arguments)}, "
                    "@jakarta.annotation.Nullable Integer limit, "
                    "@jakarta.annotation.Nullable Integer offset)"
                )
                if paginated not in source:
                    raise ValueError(f"Missing paginated {method} in {path}")
                bridge = (
                    "\n    /** Request history without explicit pagination. */\n"
                    f"{signature} throws WebClientResponseException {{\n"
                    f"        return {method}({', '.join(names)}, null, null);\n"
                    "    }\n"
                )
                position = source.rfind("}")
                source = source[:position] + bridge + source[position:]
            path.write_text(source)
    preserve_java_model(root)


def preserve_java_model(root: Path) -> None:
    path = root / "src/main/java/com/firefly/flyquery/model/SemanticVersionRead.java"
    source = path.read_text()
    if "public UUID getParentId()" in source and "public UUID getMetricId()" in source:
        return
    aliases = []
    for current, previous, field_type, wire_name, constant in (
        ("MetricId", "ParentId", "UUID", "parent_id", "PARENT_ID"),
        ("VersionNumber", "Version", "Integer", "version", "VERSION"),
    ):
        setter = f"  public void set{current}("
        if source.count(setter) != 1:
            raise ValueError(f"Missing canonical response setter {current} in {path}")
        source = source.replace(
            setter, f'  @com.fasterxml.jackson.annotation.JsonAlias("{wire_name}")\n' + setter
        )
        method = previous[0].lower() + previous[1:]
        aliases.append(
            f'  public static final String JSON_PROPERTY_{constant} = "{wire_name}";\n\n'
            "  /** Compatibility accessor for the canonical response field. */\n"
            "  @com.fasterxml.jackson.annotation.JsonIgnore\n"
            f"  public {field_type} get{previous}() {{ return get{current}(); }}\n\n"
            "  @com.fasterxml.jackson.annotation.JsonIgnore\n"
            f"  public void set{previous}({field_type} value) {{ set{current}(value); }}\n\n"
            f"  public SemanticVersionRead {method}({field_type} value) {{\n"
            f"    set{current}(value);\n    return this;\n  }}\n\n"
        )
    position = source.rfind("}")
    source = source[:position] + "\n" + "".join(aliases) + source[position:]
    path.write_text(source)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("language", choices=("python", "java"))
    parser.add_argument("root", type=Path)
    arguments = parser.parse_args()
    {"python": preserve_python, "java": preserve_java}[arguments.language](arguments.root)
    for tier in ("", "Agent"):
        for kind in ("Dimensions", "Metrics"):
            document = arguments.root / "docs" / f"{tier}Semantic{kind}Api.md"
            if document.exists():
                lines = document.read_text().splitlines(keepends=True)
                document.write_text(
                    "".join(
                        line.rstrip() + "\n" if "limit" in line or "offset" in line else line
                        for line in lines
                    )
                )
    document = arguments.root / "docs/SemanticVersionRead.md"
    if document.exists():
        source = document.read_text().replace(" | \n", " |\n")
        if "## Compatibility accessors" not in source:
            source += (
                "\n## Compatibility accessors\n\n"
                "The response uses `metric_id` and `version_number`. "
                "Existing accessors for `parent_id` and `version` continue to address those values. "
                "Deserialization accepts both property names and serialization uses the canonical names.\n"
            )
        document.write_text(source)


if __name__ == "__main__":
    main()
