# Copyright 2024-2026 Firefly Software Foundation
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Build the standalone SDK generator input from the served OpenAPI document.

The v1 manifest records published client names, parameter lists and string
signatures. Review the reported JSON pointer when a route changes, then update
only the affected compatibility rule and run `task openapi-snapshot`. The
server and its documentation always use the original document.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from typing import Any

Document = dict[str, Any]
_RULES = json.loads(Path(__file__).with_name("sdk_contract_compat.v1.json").read_text())
_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_SCHEMAS = "#/components/schemas/"


def _pointer(base: str, key: str | int) -> str:
    return base + "/" + str(key).replace("~", "~0").replace("/", "~1")


def _object(value: Any, location: str) -> Document:
    if not isinstance(value, dict):
        raise ValueError(f"{location}: expected an object")
    return value


def _field(node: Document, key: str, base: str) -> Any:
    _object(node, base)
    if key not in node:
        raise ValueError(f"{_pointer(base, key)}: missing compatibility target")
    return node[key]


# Traverse only schema and OpenAPI objects. Examples, defaults and extensions
# can contain literal "$ref" keys and must keep their original values.
_SINGLE = {
    "document": {"components": "components"},
    "path": {method: "operation" for method in _METHODS},
    "operation": {"requestBody": "requestBody"},
    "parameter": {"schema": "schema"},
    "header": {"schema": "schema"},
    "media": {"schema": "schema"},
    "schema": dict.fromkeys(
        (
            "items",
            "additionalProperties",
            "contains",
            "if",
            "then",
            "else",
            "not",
            "propertyNames",
            "unevaluatedProperties",
            "unevaluatedItems",
            "contentSchema",
        ),
        "schema",
    ),
}
_COLLECTION = {
    "document": {"paths": "path", "webhooks": "path"},
    "components": {
        "schemas": "schema",
        "parameters": "parameter",
        "headers": "header",
        "responses": "response",
        "requestBodies": "requestBody",
        "callbacks": "callback",
        "pathItems": "path",
        "links": "link",
        "securitySchemes": "securityScheme",
        "examples": "example",
    },
    "path": {"parameters": "parameter"},
    "operation": {"parameters": "parameter", "responses": "response", "callbacks": "callback"},
    "requestBody": {"content": "media"},
    "response": {"content": "media", "headers": "header", "links": "link"},
    "parameter": {"content": "media", "examples": "example"},
    "header": {"content": "media", "examples": "example"},
    "media": {"examples": "example", "encoding": "encoding"},
    "encoding": {"headers": "header"},
    "schema": dict.fromkeys(
        (
            "$defs",
            "properties",
            "patternProperties",
            "dependentSchemas",
            "oneOf",
            "anyOf",
            "allOf",
            "prefixItems",
        ),
        "schema",
    ),
}


def _objects(kind: str, node: Any, location: str) -> Iterator[tuple[str, Document, str]]:
    if not isinstance(node, dict):
        return
    yield kind, node, location
    for key, child_kind in _SINGLE.get(kind, {}).items():
        if key in node:
            yield from _objects(child_kind, node[key], _pointer(location, key))
    for key, child_kind in _COLLECTION.get(kind, {}).items():
        children = node.get(key, {})
        entries = enumerate(children) if isinstance(children, list) else children.items()
        for name, child in entries:
            if key in ("paths", "responses") and str(name).startswith("x-"):
                continue
            yield from _objects(child_kind, child, _pointer(_pointer(location, key), name))
    if kind == "callback":
        for expression, path in node.items():
            if expression != "$ref" and not expression.startswith("x-"):
                yield from _objects("path", path, _pointer(location, expression))


def _resolve(document: Document, ref: str, location: str) -> Any:
    target: Any = document
    try:
        for part in ref[2:].split("/"):
            key = part.replace("~1", "/").replace("~0", "~")
            target = target[int(key) if isinstance(target, list) else key]
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise ValueError(f"{location}: dangling reference {ref!r}") from error
    return target


def _request_cost_guard(document: Document, roots: list, cost_fields: set[int]) -> None:
    """A broader decoder must never become a request type, even through a shared model."""
    for kind, node, root in roots:
        stack = [(kind, node, root)]
        visited: set[int] = set()
        while stack:
            kind, target, location = stack.pop()
            if id(target) in visited:
                continue
            visited.add(id(target))
            for child_kind, child, pointer in _objects(kind, target, location):
                if id(child) in cost_fields:
                    raise ValueError(f"{root}: request reaches a response-only cost decoder at {pointer}")
                ref = child.get("$ref", "")
                if ref.startswith("#/"):
                    stack.append((child_kind, _resolve(document, ref, _pointer(pointer, "$ref")), ref))


def _project_components(document: Document) -> None:
    schemas = _field(_field(document, "components", "#"), "schemas", "#/components")
    renames = {f"Paginated_{model}_": f"Paginated[{model}]" for model in _RULES["paginated_models"]}
    for old, new in renames.items():
        schema = _field(schemas, old, "#/components/schemas")
        if new in schemas:
            raise ValueError(f"{_SCHEMAS}{new}: component rename collision")
        if _object(schema, _SCHEMAS + old).get("title") != new:
            raise ValueError(f"{_SCHEMAS}{old}/title: expected {new!r}")

    cost_fields = []
    for model, properties in _RULES["cost_properties"].items():
        schema = _field(schemas, model, "#/components/schemas")
        props = _field(schema, "properties", _SCHEMAS + model)
        for name in properties:
            location = f"{_SCHEMAS}{model}/properties/{name}"
            prop = _field(props, name, f"{_SCHEMAS}{model}/properties")
            if prop != {"type": "string", "title": name.replace("_", " ").title()}:
                raise ValueError(f"{location}: expected the exact serialized decimal string schema")
            cost_fields.append(prop)

    # Validate against the original names before moving any target. Record
    # edits so reference chains and request reachability see one consistent graph.
    edits = []
    request_roots = []
    for kind, obj, pointer in _objects("document", document, "#"):
        if kind in ("requestBody", "parameter"):
            request_roots.append((kind, obj, pointer))
        ref = obj.get("$ref", "")
        if ref.startswith("#/"):
            _resolve(document, ref, _pointer(pointer, "$ref"))
            if ref.startswith(_SCHEMAS):
                name, suffix, tail = ref[len(_SCHEMAS) :].partition("/")
                if name in renames:
                    edits.append((obj, "$ref", _SCHEMAS + renames[name] + suffix + tail))
        if kind == "schema":
            mapping = obj.get("discriminator", {}).get("mapping", {})
            for value, target in mapping.items():
                if target in renames:
                    edits.append((mapping, value, renames[target]))
                elif target.startswith("#/"):
                    _resolve(document, target, _pointer(pointer + "/discriminator/mapping", value))
                    if target.startswith(_SCHEMAS) and target[len(_SCHEMAS) :] in renames:
                        edits.append((mapping, value, _SCHEMAS + renames[target[len(_SCHEMAS) :]]))

    _request_cost_guard(document, request_roots, {id(prop) for prop in cost_fields})
    for obj, key, target in edits:
        obj[key] = target
    for old, new in renames.items():
        schemas[new] = schemas.pop(old)
    for prop in cost_fields:
        del prop["type"]
        prop["anyOf"] = [{"type": "number"}, {"type": "string"}]


def _project_operation(op: Document, rule: Document, pointer: str) -> None:
    if _object(op, pointer).get("tags") != rule["tags"]:
        raise ValueError(f"{pointer}/tags: SDK class grouping changed")
    if "rename" in rule:
        source, public = rule["rename"]
        if op.get("operationId") != source:
            raise ValueError(f"{pointer}/operationId: expected {source!r}")
        op["operationId"] = public

    parameters = _field(op, "parameters", pointer)
    if not isinstance(parameters, list):
        raise ValueError(f"{pointer}/parameters: expected a parameter array")
    indexed = {}
    for index, param in enumerate(parameters):
        location = f"{pointer}/parameters/{index}"
        identity = (
            _object(param, location).get("$ref")
            or f"{_field(param, 'in', location)}:{_field(param, 'name', location)}"
        )
        if identity in indexed:
            raise ValueError(f"{location}: duplicate parameter {identity!r}")
        indexed[identity] = (param, location)
    order = rule["parameters"]
    if len(set(order)) != len(order) or indexed.keys() != set(order):
        raise ValueError(f"{pointer}/parameters: review the public parameter list {list(indexed)!r}")

    for identity, expected in rule.get("string_formats", {}).items():
        if identity not in indexed:
            raise ValueError(f"{pointer}/parameters: missing {identity!r} string signature target")
        param, location = indexed[identity]
        schema = _object(_field(param, "schema", location), location + "/schema")
        if schema.get("type") != "string":
            raise ValueError(f"{location}/schema/type: expected a string")
        if expected not in {"uuid", "date-time"} or schema.get("format") != expected:
            raise ValueError(f"{location}/schema/format: expected a string with format {expected!r}")
        del schema["format"]
    op["parameters"] = [indexed[key][0] for key in order]


def project_sdk_contract(live: Document) -> Document:
    """Return an independent generator document or report the stale rule's JSON pointer."""
    document = deepcopy(live)
    paths = _field(document, "paths", "#")
    for operation, rule in _RULES["operations"].items():
        method, path = operation.split(" ", 1)
        item = _field(paths, path, "#/paths")
        pointer = _pointer("#/paths", path)
        op = _field(item, method.lower(), pointer)
        _project_operation(op, rule, pointer + "/" + method.lower())
    # Legacy operation IDs may repeat across API classes, but two methods in
    # the same class must never acquire the same published name.
    methods = set()
    for path, item in paths.items():
        if path.startswith("x-"):
            continue
        for method in _METHODS:
            if method not in item:
                continue
            op = item[method]
            for tag in op.get("tags", []):
                name = op.get("operationId")
                if name is None:
                    continue
                if (tag, name) in methods:
                    pointer = _pointer("#/paths", path) + f"/{method}/operationId"
                    raise ValueError(f"{pointer}: duplicate method {tag}.{name}")
                methods.add((tag, name))
    _project_components(document)
    document["tags"].sort(key=lambda tag: tag["name"])
    return document


def verify_sdk_snapshot(live: Document, snapshot: Document) -> None:
    """Check every JSON value, including array order and boolean versus numeric types."""
    projected = project_sdk_contract(live)
    if json.dumps(projected, sort_keys=True) != json.dumps(snapshot, sort_keys=True):
        raise ValueError("SDK contract drift. Run task openapi-snapshot and inspect the complete diff.")
