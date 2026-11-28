# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Generate explicit v2 facades from the established content-source methods."""

import argparse
import ast
import copy
import re
import subprocess
import sys
from pathlib import Path

from folder_contract import TYPES, folder_rows

ROOT = Path(__file__).resolve().parents[2]


def render():
    contract = ast.parse((ROOT / "tools/sdk/contract.py").read_text())
    rows = next(
        ast.literal_eval(node.value)
        for node in contract.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "rows" for t in node.targets)
    )
    entries = [line.split("|") for line in folder_rows(rows).splitlines()]
    original = ast.parse(
        (ROOT / "sdk/python/src/koinon_sdk/content_sources_client.py").read_text()
    )
    cls = next(node for node in original.body if isinstance(node, ast.ClassDef))
    names = {entry[1].removeprefix("folder_") for entry in entries}
    methods = []
    for method in cls.body:
        if not isinstance(method, ast.AsyncFunctionDef) or method.name not in names:
            continue
        method = copy.deepcopy(method)
        method.name = "folder_" + method.name
        for node in ast.walk(method):
            if isinstance(node, ast.Name) and node.id in TYPES:
                node.id = TYPES[node.id]
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_request"
            ):
                node.keywords.append(
                    ast.keyword(arg="api_version", value=ast.Constant(2))
                )
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "VersionedMappingOutput"
                and node.func.attr == "model_validate"
            ):
                node.func = ast.Attribute(
                    value=ast.Call(
                        func=ast.Name(id="TypeAdapter"),
                        args=[ast.Name(id="VersionedMappingOutput")],
                        keywords=[],
                    ),
                    attr="validate_python",
                )
        methods.append(method)
    assert len(methods) == len(entries), (
        "Every folder operation requires a typed Python facade"
    )
    imports = [
        node for node in original.body if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    imports = [
        node
        for node in imports
        if not isinstance(node, ast.ImportFrom)
        or node.module not in {"abc", "koinon_sdk.folder_sources_client"}
    ]
    imports.append(
        ast.ImportFrom(
            module="koinon_sdk.folder_sources",
            names=[ast.alias(name=n) for n in sorted(set(TYPES.values()))],
            level=0,
        )
    )
    imports.append(
        ast.ImportFrom(
            module="abc",
            names=[ast.alias(name="ABC"), ast.alias(name="abstractmethod")],
            level=0,
        )
    )
    abstracts = [
        copy.deepcopy(node)
        for node in cls.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name in {"_tenant", "_request"}
    ]
    module = ast.fix_missing_locations(
        ast.Module(
            body=imports
            + [
                ast.ClassDef(
                    name="FolderSourcesClientMixin",
                    bases=[ast.Name(id="ABC")],
                    keywords=[],
                    body=abstracts + methods,
                    decorator_list=[],
                )
            ],
            type_ignores=[],
        )
    )
    python = (
        '# Copyright 2026 Firefly Software Foundation\n# SPDX-License-Identifier: Apache-2.0\n"""Generated explicit v2 methods; legacy methods retain v1 semantics."""\n'
        + ast.unparse(module)
        + "\n"
    )
    python = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--select",
            "I,F401",
            "--fix",
            "--stdin-filename",
            str(ROOT / "sdk/python/src/koinon_sdk/folder_sources_client.py"),
        ],
        input=python,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    python = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "format",
            "--stdin-filename",
            str(ROOT / "sdk/python/src/koinon_sdk/folder_sources_client.py"),
        ],
        input=python,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    original_ts = (ROOT / "sdk/typescript/src/content-sources.ts").read_text()
    ts_lines = []
    for _, _, ts, _, _ in entries:
        method = ts.split(".")[-1]
        legacy = method.removeprefix("folder")
        legacy = legacy[0].lower() + legacy[1:]
        line = next(
            line
            for line in original_ts.splitlines()
            if line.strip().startswith(legacy + ":")
        )
        line = line.replace(legacy + ":", method + ":", 1)
        for old, new in TYPES.items():
            line = re.sub(r"\b" + old + r"\b", new, line)
        line = line.replace("{...options", "{...options,apiVersion:2")
        line = line.replace(",options),", ",{...options,apiVersion:2}),")
        ts_lines.append(line)
    types = sorted(
        {
            n
            for line in ts_lines
            for n in re.findall(r"\b(?:Source|Folder|Versioned)[A-Z]\w*", line)
        }
    )
    ts = "// Copyright 2026 Firefly Software Foundation\n// SPDX-License-Identifier: Apache-2.0\n// Generated explicit v2 methods.\nimport type {KoinonTransport,RequestOptions} from './transport.js';\n"
    ts += (
        "import type {"
        + ",".join(types)
        + "} from './generated.js';\nconst id=encodeURIComponent;\nexport function createFolderSourcesApi(transport:KoinonTransport){\n return {\n"
        + "\n".join(ts_lines)
        + "\n };\n}\n"
    )
    return {
        "sdk/python/src/koinon_sdk/folder_sources_client.py": python,
        "sdk/typescript/src/folder-sources.ts": ts,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for name, content in render().items():
        path = ROOT / name
        if args.check:
            assert path.exists() and path.read_text() == content, (
                f"Stale folder facade: {name}"
            )
        else:
            path.write_text(content)
