#!/usr/bin/env python3
# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Preserve public callers after regenerating pagination and JSON responses."""

from __future__ import annotations

import argparse
import ast
import re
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
    preserve_python_json_responses(root)


def preserve_python_json_responses(root: Path) -> None:
    """Expose parsed objects additively while keeping None-returning methods."""
    for api, old, new in (
        ("version", "version", "version_read"),
        ("agent_version", "version", "version_read"),
        ("workspaces", "purge", "purge_accepted"),
    ):
        path = root / "flyquery_sdk/api" / f"{api}_api.py"
        source = path.read_text()
        if f"    async def {new}(" in source:
            continue
        lines = source.splitlines(keepends=True)
        methods = [
            node
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name in {old, old + "_with_http_info", old + "_without_preload_content"}
        ]
        if len(methods) != 3:
            raise ValueError(f"Expected three {old} methods in {path}")
        bridges = []
        for node in reversed(methods):
            suffix = node.name[len(old) :]
            expected = {
                "": "Dict[str, object]",
                "_with_http_info": "ApiResponse[Dict[str, object]]",
                "_without_preload_content": "RESTResponseType",
            }[suffix]
            if ast.unparse(node.returns) != expected:
                raise ValueError(f"Unexpected {node.name} response in {path}: {ast.unparse(node.returns)}")
            start, end = node.lineno - 1, node.body[0].lineno - 1
            signature = "".join(lines[start:end])
            lines[start:end] = signature.replace(f"def {old}{suffix}(", f"def {new}{suffix}(").splitlines(
                keepends=True
            )
            signature = signature.replace("Dict[str, object]", "None")
            arguments = ",\n".join(
                f"            {arg.arg}={arg.arg}" for arg in node.args.args if arg.arg != "self"
            )
            call = f"await self.{new}{suffix}(\n{arguments}\n        )"
            if suffix == "_with_http_info":
                body = (
                    f"        response = {call}\n"
                    "        return ApiResponse[None](\n"
                    "            status_code=response.status_code, headers=response.headers,\n"
                    "            data=None, raw_data=response.raw_data,\n"
                    "        )\n"
                )
            elif suffix == "_without_preload_content":
                body = f"        return {call}\n"
            else:
                body = f"        {call}\n        return None\n"
            bridges.append(
                "\n    @validate_call\n"
                + signature
                + f'        """Compatibility entry point; use {new} to read the JSON body."""\n'
                + body
            )
        path.write_text("".join(lines) + "".join(reversed(bridges)))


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
            summary = f"     * Return {kind.lower()[:-1]} versions in chronological order.\n"
            source = source.replace(summary + "     * \n", summary + "     *\n")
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
    preserve_java_json_responses(root)
    preserve_java_cost_scalars(root)
    for api in (
        "AgentConversations",
        "AgentDatasets",
        "AgentTables",
        "AgentVersion",
        "Version",
        "Workspaces",
    ):
        path = root / "src/main/java/com/firefly/flyquery/api" / f"{api}Api.java"
        path.write_text(
            path.read_text().replace(
                "final String[] localVarAccepts = { \n", "final String[] localVarAccepts = {\n"
            )
        )


def preserve_java_json_responses(root: Path) -> None:
    """Keep the legacy generic return contracts as forwarding methods."""
    for api, old, new in (
        ("Version", "version", "versionRead"),
        ("AgentVersion", "version", "versionRead"),
        ("Workspaces", "purge", "purgeAccepted"),
    ):
        path = root / "src/main/java/com/firefly/flyquery/api" / f"{api}Api.java"
        source = path.read_text()
        if f" {new}(" in source:
            continue
        bridges = []
        for suffix, result in (
            ("", "Mono<Map<String, Object>>"),
            ("WithHttpInfo", "Mono<ResponseEntity<Map<String, Object>>>"),
            ("WithResponseSpec", "ResponseSpec"),
        ):
            pattern = (
                rf"    public {re.escape(result)} {old}{suffix}\(([^\n]*)\) "
                r"throws WebClientResponseException \{"
            )
            matches = list(re.finditer(pattern, source))
            if len(matches) != 1:
                raise ValueError(f"Unexpected {old}{suffix} response in {path}")
            match = matches[0]
            parameters = match.group(1)
            arguments = ", ".join(parameter.rsplit(" ", 1)[1] for parameter in parameters.split(", "))
            signature = match.group(0)
            source = source.replace(signature, signature.replace(f" {old}{suffix}(", f" {new}{suffix}("))
            legacy_signature = signature.replace("Map<String, Object>", "Void")
            call = f"{new}{suffix}({arguments})"
            if suffix == "WithHttpInfo":
                call += (
                    ".map(response -> new ResponseEntity<Void>(null, "
                    "response.getHeaders(), response.getStatusCode()))"
                )
            elif not suffix:
                call += ".then()"
            bridges.append(
                f"\n    /** Compatibility entry point; use {new} to read the JSON body. */\n"
                + legacy_signature
                + f"\n        return {call};\n    }}\n"
            )
        position = source.rfind("}")
        path.write_text(source[:position] + "".join(bridges) + source[position:])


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


def preserve_java_cost_scalars(root: Path) -> None:
    """Repair the generator's empty number-or-string response wrappers."""
    for name in ("CostCents", "IngestCostCents", "OtherCostCents", "QueryCostCents", "TotalCostCents"):
        path = root / "src/main/java/com/firefly/flyquery/model" / f"{name}.java"
        source = path.read_text()
        if "private Object actualInstance;" in source:
            continue
        declaration = f"public class {name} {{\n"
        constructor = f"  public {name}() {{\n  }}\n"
        if source.count(declaration) != 1 or source.count(constructor) != 1:
            raise ValueError(f"Unexpected scalar wrapper in {path}")
        source = source.replace(
            declaration,
            "@com.fasterxml.jackson.databind.annotation.JsonDeserialize("
            f"using = {name}.ScalarDeserializer.class)\n" + declaration,
        )
        source = source.replace(constructor, constructor + java_cost_scalar_members(name))
        for before, after in (
            (
                "    return true;\n  }",
                f"    return Objects.equals(actualInstance, (({name}) o).actualInstance);\n  }}",
            ),
            ("    return Objects.hash();", "    return Objects.hash(actualInstance);"),
            (
                '    sb.append("}");',
                '    sb.append("    actualInstance: ").append(toIndentedString(actualInstance))'
                '.append("\\n");\n'
                '    sb.append("}");',
            ),
        ):
            if source.count(before) != 1:
                raise ValueError(f"Unexpected scalar value methods in {path}")
            source = source.replace(before, after)
        path.write_text(source)
    for name in ("CostCents", "IngestCostCents", "OtherCostCents", "QueryCostCents", "TotalCostCents"):
        document = root / "docs" / f"{name}.md"
        if document.exists() and "## Scalar values" not in document.read_text():
            document.write_text(
                document.read_text()
                + "\n## Scalar values\n\n"
                + "This response wrapper reads JSON strings and numbers. Strings retain their text; "
                "numbers use `BigDecimal` without conversion through a floating-point value. "
                "Serialization preserves the string or number token kind. "
                "Null, object, array, and boolean tokens are rejected.\n\n"
                + f'Use `new {name}("12.50")` or `new {name}(new BigDecimal("12.50"))`. '
                "`getActualInstance()` returns the scalar. The existing no-argument constructor "
                "remains available; call `setActualInstance(value)` to populate it.\n"
            )


def java_cost_scalar_members(name: str) -> str:
    return f"""
  private Object actualInstance;

  /** Create a scalar value without changing the existing no-argument constructor. */
  public {name}(Object value) {{
    setActualInstance(value);
  }}

  @com.fasterxml.jackson.annotation.JsonValue
  public Object getActualInstance() {{
    return actualInstance;
  }}

  /** Accept the string or number shapes supported by the legacy client contract. */
  public void setActualInstance(Object value) {{
    if (value instanceof String) {{
      actualInstance = value;
    }} else if (value instanceof Number) {{
      actualInstance = new BigDecimal(value.toString());
    }} else {{
      throw new IllegalArgumentException("Expected a non-null JSON string or number");
    }}
  }}

  /** Read numeric tokens directly so decimal precision is never lost to a double. */
  public static final class ScalarDeserializer
      extends com.fasterxml.jackson.databind.deser.std.StdDeserializer<{name}> {{
    public ScalarDeserializer() {{
      super({name}.class);
    }}

    @Override
    public {name} deserialize(com.fasterxml.jackson.core.JsonParser parser,
        com.fasterxml.jackson.databind.DeserializationContext context) throws java.io.IOException {{
      if (parser.currentToken() == com.fasterxml.jackson.core.JsonToken.VALUE_STRING) {{
        return new {name}(parser.getText());
      }}
      if (parser.currentToken() == com.fasterxml.jackson.core.JsonToken.VALUE_NUMBER_INT
          || parser.currentToken() == com.fasterxml.jackson.core.JsonToken.VALUE_NUMBER_FLOAT) {{
        return new {name}(parser.getDecimalValue());
      }}
      return ({name}) context.handleUnexpectedToken({name}.class, parser);
    }}

    @Override
    public {name} getNullValue(com.fasterxml.jackson.databind.DeserializationContext context)
        throws com.fasterxml.jackson.databind.JsonMappingException {{
      return context.reportInputMismatch({name}.class, "Expected a non-null JSON string or number");
    }}
  }}
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("language", choices=("python", "java"))
    parser.add_argument("root", type=Path)
    parser.add_argument("--prune-docs", action="store_true", help="Remove generated docs before regeneration")
    arguments = parser.parse_args()
    if arguments.prune_docs:
        # Exact preserved paths are shared with each SDK's generator ignore file.
        ignored = set((arguments.root / ".openapi-generator-ignore").read_text().splitlines())
        for document in (arguments.root / "docs").glob("*.md"):
            if document.relative_to(arguments.root).as_posix() not in ignored:
                document.unlink()
        return
    {"python": preserve_python, "java": preserve_java}[arguments.language](arguments.root)
    preserve_response_docs(arguments.root, arguments.language)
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


def preserve_response_docs(root: Path, language: str) -> None:
    """Keep generated body-reading examples aligned with additive method names."""
    for api, old, new in (
        ("Version", "version", "version_read" if language == "python" else "versionRead"),
        ("AgentVersion", "version", "version_read" if language == "python" else "versionRead"),
        ("Workspaces", "purge", "purge_accepted" if language == "python" else "purgeAccepted"),
    ):
        document = root / "docs" / f"{api}Api.md"
        if not document.exists():
            continue
        source = document.read_text()
        marker = "## Compatible response accessors"
        for before, after in (
            (f"**{old}**", f"**{new}**"),
            (f"Api.md#{old})", f"Api.md#{new.lower()})"),
            (f"\n## {old}\n", f"\n## {new}\n"),
            (f" {old}(", f" {new}("),
            (f".{old}(", f".{new}("),
            (f"Api->{old}:", f"Api->{new}:"),
            (f'Api#{old}"', f'Api#{new}"'),
        ):
            source = source.replace(before, after)
        suffix = "_with_http_info" if language == "python" else "WithHttpInfo"
        raw = "_without_preload_content" if language == "python" else "WithResponseSpec"
        empty = "None" if language == "python" else "Void"
        if marker not in source:
            source += (
                f"\n{marker}\n\n"
                f"Use `{new}` to read the JSON object, or `{new}{suffix}` to read its body, "
                f"status, and headers. Existing `{old}` and `{old}{suffix}` calls retain their "
                f"`{empty}` body contract and original parameters. The HTTP-info method preserves "
                f"status and headers. `{old}{raw}` still exposes the raw response.\n"
            )
        # Preserve links from existing README method indexes to legacy calls.
        source = source.replace(marker + "\n\nUse ", marker + f"\n\n### {old}\n\nUse ")
        heading = f"# **{new}**" if language == "python" else f"## {new}\n"
        start = source.index(f"```{language}\n", source.index(heading))
        end = source.index("```", start + len(language) + 4) + 3
        source = source[:start] + response_example(api, new, language) + source[end:]
        if language == "java":
            source = source.replace(
                f"> Map&lt;String, Object&gt; {new}(",
                f"> Mono&lt;Map&lt;String, Object&gt;&gt; {new}(",
            )
        document.write_text(source)


def response_example(api: str, method: str, language: str) -> str:
    """Render executable examples for the async Python and reactive Java clients."""
    names = (
        ["FLYQUERY_AGENT_TOKEN"] if api == "AgentVersion" else ["FLYQUERY_TENANT_ID", "FLYQUERY_WORKSPACE_ID"]
    )
    if api == "Workspaces":
        names.insert(0, "FLYQUERY_WORKSPACE_ID")
    if language == "python":
        arguments = ", ".join(f'os.environ["{name}"]' for name in names)
        return (
            "```python\nimport asyncio\nimport os\n\n"
            "from flyquery_sdk import ApiClient, Configuration\n"
            f"from flyquery_sdk.api import {api}Api\n\n\n"
            "async def main():\n"
            '    async with ApiClient(Configuration(host=os.environ["FLYQUERY_URL"])) as client:\n'
            f"        api = {api}Api(client)\n"
            f"        result = await api.{method}({arguments}, _request_timeout=15.0)\n"
            "        print(result)\n\n\nasyncio.run(main())\n```"
        )
    arguments = ", ".join([*(f'System.getenv("{name}")' for name in names), "null"])
    if api == "Workspaces":
        arguments += ", null"
    return (
        "```java\nimport com.firefly.flyquery.ApiClient;\n"
        f"import com.firefly.flyquery.api.{api}Api;\n"
        "import java.time.Duration;\nimport java.util.Map;\n\n"
        "public class Example {\n    public static void main(String[] args) {\n"
        "        ApiClient client = new ApiClient();\n"
        '        client.setBasePath(System.getenv("FLYQUERY_URL"));\n'
        f"        {api}Api api = new {api}Api(client);\n"
        f"        Map<String, Object> result = api.{method}({arguments})\n"
        "            .block(Duration.ofSeconds(15));\n"
        "        System.out.println(result);\n    }\n}\n```"
    )


if __name__ == "__main__":
    main()
