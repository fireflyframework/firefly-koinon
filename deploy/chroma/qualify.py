# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Build, scan and exercise the exact Chroma and ingress images for a Linux platform."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

from deployment import DIRECTORY, docker
from exercise import ROOT, exercise

ROLES = {"chroma": "chroma.Dockerfile", "ingress": "chroma-ingress.Dockerfile"}


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def inventory(role, filename, platform, output, tag):
    os.environ["BUILDX_METADATA_PROVENANCE"] = "max"
    docker(
        "buildx",
        "build",
        "--platform",
        platform,
        "--load",
        "--provenance=false",
        "--metadata-file",
        output / f"{role}.build.json",
        "--tag",
        tag,
        "-f",
        DIRECTORY.parent / "docker" / filename,
        DIRECTORY,
    )
    rows = json.loads(docker("image", "inspect", tag, capture_output=True).stdout)
    if len(rows) != 1 or f"{rows[0]['Os']}/{rows[0]['Architecture']}" != platform:
        raise RuntimeError(f"Unexpected {role} image platform")
    image = rows[0]["Id"]
    write_json(output / f"{role}.inspect.json", rows)
    archive = output / f"{role}.tar"
    docker("image", "save", "--output", archive, image)
    subprocess.run(
        [
            "syft",
            "docker-archive:" + str(archive),
            "--source-name",
            role,
            "--source-version",
            image,
            "-o",
            "cyclonedx-json=" + str(output / f"{role}.sbom.json"),
        ],
        check=True,
    )
    subprocess.run(
        [
            "trivy",
            "image",
            "--scanners",
            "vuln",
            "--list-all-pkgs",
            "--format",
            "json",
            "--output",
            str(output / f"{role}.trivy.json"),
            "--input",
            str(archive),
        ],
        check=True,
    )
    return image


def record_disposition(output, images):
    rows = []
    evidence = output / "build-evidence"
    compiled = {
        (row["name"], str(row["version"])): row["artifact_platforms"]
        for row in json.loads((evidence / "compiled-licenses.json").read_bytes())
    }
    actual_hashes = {
        path: digest
        for digest, path in (
            line.split(None, 1)
            for line in (evidence / "build.sha256").read_text().splitlines()
        )
    }
    libraries = (evidence / "runtime-libraries.tsv").read_text().splitlines()
    owners = {line.split("\t")[1].split(":")[0] for line in libraries}
    for role, source in (
        ("chroma", "chroma.trivy.json"),
        ("ingress", "ingress.trivy.json"),
        ("chroma", "chroma.source-trivy.json"),
    ):
        report = json.loads((output / source).read_bytes())
        for group in report.get("Results", []):
            for item in group.get("Vulnerabilities", []):
                scope = "installed_image_package"
                if (
                    role == "chroma"
                    and group.get("Class") == "os-pkgs"
                    and item["PkgName"] in owners
                ):
                    scope = "linked_runtime_library_package"
                status = (
                    "update_available"
                    if item.get("FixedVersion")
                    else "requires_vendor_and_security_review"
                )
                if group.get("Type") == "cargo":
                    key = (item["PkgName"], item["InstalledVersion"])
                    artifact_roles = compiled.get(key, [])
                    if "target" in artifact_roles:
                        scope = "target_compiler_artifact"
                    elif "build_host" in artifact_roles:
                        scope = "build_host_only"
                    else:
                        scope = "workspace_lock"
                    if (
                        key == ("lru", "0.12.5")
                        and item["VulnerabilityID"] == "GHSA-rhfx-m35p-ff5j"
                        and actual_hashes.get("backports/lru-0.12.5/src/lib.rs")
                        == "df192312267790560f115025b1bf3c41b67ad2416e69c6a9355aae1e882c3bea"
                    ):
                        status = "verified_source_backport_requires_review"
                rows.append(
                    {
                        "image": images[role],
                        "report": source,
                        "target": group["Target"],
                        "package": item["PkgID"],
                        "installed": item["InstalledVersion"],
                        "fixed": item.get("FixedVersion"),
                        "advisory": item["VulnerabilityID"],
                        "severity": item["Severity"],
                        "scope": scope,
                        "status": status,
                    }
                )
    write_json(
        output / "disposition.json",
        {
            "images": images,
            "occurrences": rows,
            "approval": "pending",
            "linked_runtime_libraries": libraries,
            "sqlite_source_id": (evidence / "sqlite-source-id.txt").read_text().strip(),
        },
    )


def source_state():
    git = ["git", "-C", str(ROOT)]
    status = subprocess.check_output(
        [
            *git,
            "status",
            "--porcelain",
            "--",
            "deploy/chroma",
            "deploy/docker/chroma.Dockerfile",
            "deploy/docker/chroma-ingress.Dockerfile",
            "packages/canon",
            "packages/shared",
            "packages/storage",
            "packages/structured",
        ]
    ).strip()
    return subprocess.check_output(
        [*git, "rev-parse", "HEAD"], text=True
    ).strip(), not status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--platform", choices=["linux/amd64", "linux/arm64"], required=True
    )
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    output = options.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        parser.error(
            "Choose an empty output directory so evidence from two builds cannot mix"
        )
    commit, clean_before = source_state()
    daemon = (
        docker("info", "--format", "{{.Architecture}}", capture_output=True)
        .stdout.decode()
        .strip()
    )
    daemon_arch = {"aarch64": "arm64", "x86_64": "amd64"}.get(daemon, daemon)
    platform = options.platform
    candidate = uuid4().hex
    tags = {role: f"koinon-qualification-{role}:{candidate}" for role in ROLES}
    with tempfile.TemporaryDirectory(
        prefix="chroma-vulndb-", dir=output.parent
    ) as cache:
        # Each candidate uses one database generation across its OS and Rust scans.
        os.environ["TRIVY_CACHE_DIR"] = cache
        os.environ["TRIVY_SKIP_DB_UPDATE"] = "false"
        subprocess.run(["trivy", "image", "--download-db-only"], check=True)
        database = Path(cache) / "db"
        with (database / "trivy.db").open("rb") as stream:
            db_digest = hashlib.file_digest(stream, "sha256").hexdigest()
        write_json(
            output / "scanner-database.json",
            {
                "sha256": db_digest,
                "metadata": json.loads((database / "metadata.json").read_bytes()),
            },
        )
        os.environ["TRIVY_SKIP_DB_UPDATE"] = "true"
        images = {
            role: inventory(role, filename, platform, output, tags[role])
            for role, filename in ROLES.items()
        }
        container = (
            docker(
                "create", "--platform", platform, images["chroma"], capture_output=True
            )
            .stdout.decode()
            .strip()
        )
        try:
            docker(
                "cp",
                container + ":/usr/share/doc/koinon-chroma",
                output / "build-evidence",
            )
        finally:
            docker("rm", "-v", container)
        subprocess.run(
            [
                "trivy",
                "fs",
                "--scanners",
                "vuln",
                "--format",
                "json",
                "--output",
                str(output / "chroma.source-trivy.json"),
                str(output / "build-evidence"),
            ],
            check=True,
        )
    record_disposition(output, images)
    # Tags are unique to this execution. Compose resolves these locally, including on engines
    # whose SHA256 image IDs cannot be used as Compose image names.
    operations = exercise(
        platform,
        tags["chroma"],
        tags["ingress"],
        output,
        os.environ.get("KOINON_CHROMA_TEST_PYTHON", sys.executable),
    )
    for role, tag in tags.items():
        actual = json.loads(
            docker("image", "inspect", tag, capture_output=True).stdout
        )[0]["Id"]
        if actual != images[role]:
            raise RuntimeError(f"Image changed while testing {role}")
    commit_after, clean_after = source_state()
    clean = clean_before and clean_after and commit == commit_after
    write_json(
        output / "operations.json",
        {
            "schema_version": 1,
            "platform": platform,
            "images": images,
            "source_commit": commit,
            "source_tree_clean": clean,
            "daemon_arch": daemon_arch,
            "operations": operations,
            "execution": "native" if platform == "linux/" + daemon_arch else "emulated",
        },
    )


if __name__ == "__main__":
    main()
