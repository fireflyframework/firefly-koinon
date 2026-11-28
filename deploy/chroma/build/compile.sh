#!/bin/sh
# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
set -eu
cd /src
target=$CARGO_BUILD_TARGET
case "$target" in x86_64-unknown-linux-gnu|aarch64-unknown-linux-gnu) ;; *) exit 1 ;; esac
mkdir -p /export/evidence
cp "target/$target/release/frontend_service" /export/chroma
"$TARGET_STRIP" --strip-debug /export/chroma
readelf -h -d -V /export/chroma > /export/evidence/elf.txt
cd "/src/target/$target/release/build"
find . -path './libsqlite3-sys-*/out/libsqlite3.a' -o -path './hnswlib-*/out/libbindings.a' | sort > /tmp/archives
test "$(wc -l < /tmp/archives)" -eq 2
xargs sha256sum < /tmp/archives > /export/evidence/native-archives.sha256
cd /src
srcid=$(sed -n 's/^#define SQLITE_SOURCE_ID *"\(.*\)"/\1/p' backports/libsqlite3-sys-0.30.1/sqlite3/sqlite3.h)
test -n "$srcid"
grep -aFq "$srcid" /export/chroma
grep -aFq "$srcid" target/"$target"/release/build/libsqlite3-sys-*/out/libsqlite3.a
printf '%s\n' "$srcid" > /export/evidence/sqlite-source-id.txt
sha256sum Cargo.lock backports/libsqlite3-sys-0.30.1/sqlite3/sqlite3.c \
    backports/lru-0.12.5/src/lib.rs "$TARGET_HEADER" /export/chroma > /export/evidence/build.sha256
rustc -vV > /export/evidence/compiler.txt
printf 'target: %s\n' "$target" >> /export/evidence/compiler.txt
python3 - <<'PY'
import hashlib
import json
import os
from collections import defaultdict
import tomllib
from pathlib import Path

root = Path("/export/evidence")
version = tomllib.loads(Path("rust/cli/Cargo.toml").read_text())["package"]["version"]
(root / "version.txt").write_text(f"chroma {version}\n")
records = {}
roles = defaultdict(set)
target_dir = Path("/src/target") / os.environ["CARGO_BUILD_TARGET"]
for line in Path("/tmp/cargo-artifacts.jsonl").open():
    artifact = json.loads(line)
    if artifact["reason"] == "compiler-artifact":
        package = artifact["package_id"]
        records[package] = Path(artifact["manifest_path"])
        for name in artifact["filenames"]:
            roles[package].add("target" if Path(name).is_relative_to(target_dir) else "build_host")
(root / "compiled-packages.txt").write_text("\n".join(sorted(records)) + "\n")
inventory = []
for package, manifest in sorted(records.items()):
    metadata = tomllib.loads(manifest.read_text())["package"]
    folder = manifest.parent
    names = [p for p in folder.iterdir() if p.is_file() and p.name.lower().startswith(("license", "licence", "copyright", "notice", "copying"))]
    declared = metadata.get("license-file")
    if isinstance(declared, str) and (folder / declared).is_file():
        names.append(folder / declared)
    notices = {}
    for notice in names:
        content = notice.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        destination = root / "notices" / digest
        destination.parent.mkdir(exist_ok=True)
        if not destination.exists():
            destination.write_bytes(content)
        notices[notice.name] = digest
    inventory.append({"package": package, "name": metadata["name"], "version": metadata["version"], "artifact_platforms": sorted(roles[package]), "license": metadata.get("license"), "notices": notices})
(root / "compiled-licenses.json").write_text(json.dumps(inventory, indent=2) + "\n")
PY
cp Cargo.lock LICENSE /export/evidence/
cp backports/lru-0.12.5/LICENSE /export/evidence/lru.LICENSE
