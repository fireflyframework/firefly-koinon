#!/usr/bin/env python3
# Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
"""Collect native Chroma images and reconcile source-bound release evidence."""

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
from pathlib import Path
from xml.etree import ElementTree

from package_release import clean_commit, requires_post_26_11_12_checks

REFERENCE_RUNNERS = {"amd64": "ubuntu-24.04", "arm64": "ubuntu-24.04-arm"}
PLATFORMS = tuple(REFERENCE_RUNNERS)
ROLES = ("chroma", "ingress")
ADAPTER = {
    "test_real_concurrent_generation_writers_cannot_replace_the_winning_row",
    "test_real_generation_replay_verifies_every_member_and_isolates_retirement",
    "test_real_generation_rejects_corrupt_vectors_metadata_text_and_extra_rows",
    "test_real_crud_preserves_equal_logical_ids_and_source_membership",
    "test_real_ingress_denies_unauthenticated_and_administrative_requests",
    *{
        f"test_real_readiness_rejects_mismatched_contract_and_transport[{case}]"
        for case in ("identity", "profile", "dimension", "credential", "tls")
    },
}
RESTART = {
    "test_real_restart_retains_collection_identity_profile_and_scoped_records",
    "test_real_restart_preserves_exact_generation_without_rewriting_it",
}
PRODUCT_MODULES = {
    "projection_search": "tests.integration.test_projection_search",
    "projection_retirement": "tests.integration.test_projection_retirement",
    "projection_promotion": "tests.integration.test_projection_promotion",
    "projection_recovery": "tests.integration.test_projection_recovery",
    "mixed_folder": "tests.integrations.content_sources.test_folder_sync_execution_postgres",
}
CASES = {
    "projection_retirement": {
        "test_runtime_cannot_release_retained_generations",
        "test_retirement_requires_explicit_release_and_resumes_an_interrupted_delete",
        "test_pending_replay_keeps_its_predecessor_generation",
        "test_deleted_source_generation_respects_existing_readers_and_retention",
        "test_operator_retires_a_preexisting_orphan_by_exact_generation",
    },
    "projection_search": {
        "test_public_search_selects_current_generations_and_rejects_incomplete_reads"
    },
    "projection_promotion": {
        f"test_restart_reuses_output_and_rechecks_committed_generation[{interruption}]"
        for interruption in ("authority_revoked", "lost_add_response")
    },
    "projection_recovery": {
        "test_differently_timed_restores_and_same_uuid_cannot_reuse_remote_or_sql_receipts",
        "test_bootstrap_rechecks_workspace_completeness_and_operator_epoch_at_cutover",
    },
    "mixed_folder": {
        "test_one_folder_publishes_real_pdf_and_workbook_and_recovers_without_reprocessing[chroma-mixed-postgres]"
    },
    "adapter": ADAPTER,
    "seed": RESTART,
    "graceful_restart": RESTART,
    "unavailable": {
        "test_real_backend_unavailable_fails_readiness_and_prevents_data_operations"
    },
    "forced_recovery": RESTART,
    "restore": RESTART,
}
BUILD_RECORDS = (
    "native-archives.sha256",
    "compiled-packages.txt",
    "elf.txt",
    "ldd.txt",
    "sqlite-source-id.txt",
    "build.sha256",
    "compiler.txt",
    "Cargo.lock",
)
FILES = {
    "operations.json",
    "capacity.json",
    "rollback.junit.xml",
    "chroma.source-trivy.json",
    "disposition.json",
    *(f"{stage}.junit.xml" for stage in CASES),
    *(f"build-evidence/{name}" for name in BUILD_RECORDS),
    *(
        f"{role}.{suffix}"
        for role in ROLES
        for suffix in ("inspect.json", "build.json", "sbom.json", "trivy.json", "tar")
    ),
}
REPOSITORY = "fireflyframework/firefly-koinon"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    require(
        path.is_file() and not path.is_symlink(), f"Missing regular file: {path.name}"
    )
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def document(path):
    require(path.is_file() and not path.is_symlink(), f"Missing evidence: {path}")
    return json.loads(path.read_bytes())


class JUnitTreeBuilder(ElementTree.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError("JUnit evidence cannot declare a DTD")


def read_junit(path):
    require(
        path.is_file() and not path.is_symlink(), f"Missing regular JUnit file: {path}"
    )
    limit = 1024 * 1024
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, f"JUnit evidence exceeds 1 MiB: {path.name}")
    return ElementTree.fromstring(
        data, parser=ElementTree.XMLParser(target=JUnitTreeBuilder())
    )


def check_junit(path, stage):
    result = read_junit(path)
    cases = result.findall(".//testcase")
    expected = RESTART if stage == "rollback" else CASES[stage]
    require(
        {case.get("name") for case in cases} == expected
        and len(cases) == len(expected)
        and (
            stage not in PRODUCT_MODULES
            or all(case.get("classname") == PRODUCT_MODULES[stage] for case in cases)
        )
        and all(
            len(
                case.findall("failure")
                + case.findall("error")
                + case.findall("skipped")
            )
            == 0
            for case in cases
        ),
        f"Required tests missing, skipped or failed: {stage}",
    )


def read_operations(folder, arch, commit):
    report = document(folder / "operations.json")
    require(
        report.get("schema_version") == 1
        and report.get("source_commit") == commit
        and report.get("platform") == f"linux/{arch}"
        and report.get("daemon_arch") == arch
        and report.get("execution") == "native"
        and report.get("source_tree_clean") is True,
        "Native Chroma operation identity mismatch",
    )
    images = report.get("images")
    require(
        isinstance(images, dict)
        and set(images) == set(ROLES)
        and all(re.fullmatch(r"sha256:[0-9a-f]{64}", v) for v in images.values())
        and len(set(images.values())) == 2,
        "Invalid Docker image identities",
    )
    require(set(report["operations"]) == set(CASES), "Incomplete Chroma runtime stages")
    for stage in CASES:
        observation = report["operations"][stage]
        require(
            type(observation["exit_code"]) is int
            and observation["exit_code"] == 0
            and observation["junit"] == f"{stage}.junit.xml",
            f"Failed Chroma stage: {stage}",
        )
        if stage in PRODUCT_MODULES:
            require(
                observation.get("images") == images,
                f"Product test image mismatch: {stage}",
            )
        check_junit(folder / observation["junit"], stage)
    measurements = document(folder / "capacity.json")
    rollback = measurements.get("rollback", {})
    require(
        rollback.get("restored_original_volume") is True
        and rollback.get("junit") == "rollback.junit.xml",
        "Missing original-volume rollback evidence",
    )
    check_junit(folder / "rollback.junit.xml", "rollback")
    require(
        measurements["storage"]["service"] == "koinon-chroma"
        and not measurements["storage"]["alerts"]
        and 0
        < measurements["storage"]["free_bytes"]
        <= measurements["storage"]["capacity_bytes"]
        and measurements["bytes_backed_up"] > 0
        and re.fullmatch(r"[0-9a-f]{64}", measurements["backup_sha256"])
        and {"disk_space_low", "collection_unavailable"}
        <= {
            event
            for payload in measurements["alerts_received"]
            for event in payload["alerts"]
        },
        "Missing native monitoring or backup evidence",
    )
    return images


def image_identity(folder, role, arch, image):
    rows = document(folder / f"{role}.inspect.json")
    require(
        isinstance(rows, list) and len(rows) == 1,
        f"Expected one inspected {role} image",
    )
    inspected = rows[0]
    require(
        inspected["Os"] == "linux" and inspected["Architecture"] == arch,
        f"{role} runs on a different platform",
    )
    archive = folder / f"{role}.tar"
    with tarfile.open(archive, "r:") as tar:
        manifests = json.load(tar.extractfile("manifest.json"))
        require(len(manifests) == 1, f"Expected one archived {role} image")
        config_bytes = tar.extractfile(manifests[0]["Config"]).read()
        config_id = "sha256:" + hashlib.sha256(config_bytes).hexdigest()
        config = json.loads(config_bytes)
        require(
            config["os"] == "linux"
            and config["architecture"] == arch
            and len(manifests[0]["Layers"]) == len(config["rootfs"]["diff_ids"]) > 0,
            f"Invalid {role} Docker archive",
        )
        for layer, expected in zip(
            manifests[0]["Layers"], config["rootfs"]["diff_ids"], strict=True
        ):
            require(tar.getmember(layer).isfile(), f"Missing {role} Docker layer")
            # The verified Docker config names the uncompressed layer digest.
            with (
                tar.extractfile(layer) as raw,
                (
                    gzip.GzipFile(fileobj=raw)
                    if raw.peek(2)[:2] == b"\x1f\x8b"
                    else raw
                ) as content,
            ):
                actual = "sha256:" + hashlib.file_digest(content, "sha256").hexdigest()
            require(
                actual == expected,
                f"Archived {role} layer differs from its image config",
            )
        build = document(folder / f"{role}.build.json")
        require(
            build.get("buildx.build.provenance"), f"Missing {role} Buildx provenance"
        )
        built = build["containerimage.digest"]
        if "containerimage.descriptor" in build:
            require(
                build["containerimage.descriptor"]["digest"] == built,
                "Buildx descriptor digest mismatch",
            )
        if (
            built != config_id
            and build.get("containerimage.config.digest") != config_id
        ):
            require(
                re.fullmatch(r"sha256:[0-9a-f]{64}", built),
                "Invalid Buildx manifest digest",
            )
            built_bytes = tar.extractfile("blobs/sha256/" + built[7:]).read()
            require(
                "sha256:" + hashlib.sha256(built_bytes).hexdigest() == built
                and json.loads(built_bytes)["config"]["digest"] == config_id,
                "Buildx manifest differs from archived image",
            )
        # Docker's containerd store may expose the OCI manifest digest as Id.
        # In that case check its bytes and its link to the archived config.
        if image != config_id:
            raw = tar.extractfile(
                "blobs/sha256/" + image.removeprefix("sha256:")
            ).read()
            manifest = json.loads(raw)
            require(
                "sha256:" + hashlib.sha256(raw).hexdigest() == image
                and manifest["config"]["digest"] == config_id,
                "OCI manifest identity mismatch",
            )
    require(inspected["Id"] == image, f"Runtime and inspected {role} image differ")
    return config_id


def collect(folder, arch, commit, run_id, attempt, export, source):
    source_tree = clean_commit(source, commit)
    images = read_operations(folder, arch, commit)
    for role, image in images.items():
        archive = folder / f"{role}.tar"
        if not archive.exists():
            subprocess.run(
                ["docker", "image", "save", "--output", str(archive), image], check=True
            )
        image_identity(folder, role, arch, image)
    with tempfile.TemporaryDirectory() as temp:
        container = subprocess.check_output(
            ["docker", "create", images["chroma"]], text=True
        ).strip()
        try:
            executable = Path(temp) / "chroma"
            subprocess.run(
                ["docker", "cp", f"{container}:/usr/local/bin/chroma", str(executable)],
                check=True,
            )
            binary = digest(executable)
        finally:
            subprocess.run(["docker", "rm", "-v", container], check=True)
    require(
        binary == build_hashes(folder)["/export/chroma"],
        "Running image contains a different Chroma binary",
    )
    # Only public qualification inputs are exported. The producer's work area
    # can contain short-lived credentials and debug logs.
    result = {
        "source_commit": commit,
        "platform": f"linux/{arch}",
        "run_id": run_id,
        "run_attempt": attempt,
        "binary_sha256": binary,
        "source_tree": source_tree,
        "files": {name: digest(folder / name) for name in sorted(FILES)},
    }
    export.mkdir()
    for name in FILES:
        destination = export / name
        destination.parent.mkdir(exist_ok=True, parents=True)
        os.link(folder / name, destination)
    (export / "candidate.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n"
    )


def build_hashes(folder):
    result = {}
    for line in (folder / "build-evidence/build.sha256").read_text().splitlines():
        value, path = line.split(None, 1)
        require(
            re.fullmatch(r"[0-9a-f]{64}", value) and path not in result,
            "Invalid build hashes",
        )
        result[path] = value
    return result


def advisories(report):
    result = set()
    for row in report["Results"]:
        require(
            not any(
                row.get(field)
                for field in (
                    "Secrets",
                    "Misconfigurations",
                    "ExperimentalModifiedFindings",
                )
            ),
            "Unexpected unreviewed scanner finding",
        )
        for finding in row.get("Vulnerabilities", []):
            result.add(
                (
                    row["Target"],
                    finding["VulnerabilityID"],
                    finding["PkgID"],
                    finding["InstalledVersion"],
                )
            )
    return result


def check_scan(folder, role, arch, image, config_id):
    report = document(folder / f"{role}.trivy.json")
    metadata = report["Metadata"]
    require(
        report.get("SchemaVersion") == 2
        and report.get("ArtifactType") == "container_image"
        and metadata["ImageID"] == config_id
        and metadata["ImageConfig"]["architecture"] == arch
        and metadata["ImageConfig"]["os"] == "linux"
        and metadata.get("OS", {}).get("Family")
        and not metadata["OS"].get("EOSL")
        and any(
            row["Class"] == "os-pkgs"
            and row.get("Type") == metadata["OS"]["Family"]
            and any(
                pkg.get("Name") and pkg.get("Version")
                for pkg in row.get("Packages", [])
            )
            for row in report["Results"]
        ),
        f"Missing or mismatched {role} OS scan",
    )
    sbom = document(folder / f"{role}.sbom.json")
    subject = sbom["metadata"]["component"]
    require(
        subject.get("name") == role and subject.get("version") == image,
        f"SBOM describes a different {role} image",
    )
    require(
        sbom.get("bomFormat") == "CycloneDX"
        and sbom["metadata"]["component"]["type"] == "container"
        and any(
            c.get("purl", "").startswith(("pkg:deb/", "pkg:apk/", "pkg:rpm/"))
            for c in sbom["components"]
        ),
        f"Missing {role} container inventory",
    )
    return advisories(report)


def approval_path(commit):
    require(re.fullmatch(r"[0-9a-f]{40}", commit), "Full Chroma source commit required")
    return Path(__file__).resolve().parent / "chroma-approvals" / commit


def read_approval(commit):
    folder = approval_path(commit)
    approval = document(folder / "approval.json")
    require(
        approval["source_commit"] == commit
        and set(approval["platforms"]) == set(PLATFORMS),
        "Incomplete source-bound production Chroma review",
    )
    for key in ("run_id", "run_attempt"):
        require(
            type(approval[key]) is int and approval[key] > 0, f"Invalid candidate {key}"
        )
    return approval


def validate_reference_job(jobs, arch, target, attempt):
    require(
        target.get("run_attempt") == attempt
        and any(
            job["html_url"] == target["target_id"]
            and job["name"] == f"Chroma reference ({arch})"
            and job["conclusion"] == "success"
            and REFERENCE_RUNNERS[arch] in job["labels"]
            and "self-hosted" not in job["labels"]
            for job in jobs
        ),
        "GitHub did not confirm the reviewed native reference job",
    )


def fetch(source, commit, destination):
    if not requires_post_26_11_12_checks(source, commit):
        return
    require(
        os.environ.get("GITHUB_REF") == "refs/heads/main"
        and os.environ.get("GITHUB_REPOSITORY") == REPOSITORY,
        "Production Chroma review must come from the merged release operator",
    )
    approval = read_approval(commit)
    run = json.loads(
        subprocess.check_output(
            ["gh", "api", f"repos/{REPOSITORY}/actions/runs/{approval['run_id']}"]
        )
    )
    require(
        run["event"] == "workflow_dispatch"
        and run["head_branch"] == "main"
        and run["path"] == ".github/workflows/release-assembly.yml"
        and run["repository"]["full_name"] == REPOSITORY
        and run["head_repository"]["full_name"] == REPOSITORY
        and run["run_attempt"] == approval["run_attempt"]
        and run["conclusion"] == "success",
        "Untrusted or incomplete native Chroma candidate run",
    )
    jobs = json.loads(
        subprocess.check_output(
            [
                "gh",
                "api",
                f"repos/{REPOSITORY}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100",
            ]
        )
    )["jobs"]
    for arch in PLATFORMS:
        target = document(approval_path(commit) / arch / "target.json")
        validate_reference_job(jobs, arch, target, run["run_attempt"])
        subprocess.run(
            [
                "gh",
                "run",
                "download",
                str(approval["run_id"]),
                "--repo",
                REPOSITORY,
                "--name",
                f"chroma-{commit}-{arch}-{approval['run_attempt']}",
                "--dir",
                str(destination / arch),
            ],
            check=True,
        )


def review_findings(reviews, actual):
    reviewed = set()
    for row in reviews:
        identity = (
            row["scan"],
            row["target"],
            row["advisory"],
            row["package_id"],
            row["version"],
        )
        require(
            row["disposition"] in {"not_affected", "accepted_risk"}
            and isinstance(row["rationale"], str)
            and row["rationale"].strip()
            and isinstance(row["reference"], str)
            and row["reference"].startswith("https://")
            and identity not in reviewed,
            "Invalid independent Chroma security disposition",
        )
        reviewed.add(identity)
    require(reviewed == actual, "Unresolved or stale Chroma security dispositions")


REVIEW_FILES = (
    "security.json",
    "target.json",
    "monitor.json",
    "pressure.json",
    "receiver.json",
    "capacity.json",
    "before.json",
    "restored.json",
    "recovery.md",
)


def check_target(folder, candidate, images, arch, commit, candidate_sha):
    target = document(folder / "target.json")
    require(
        target["source_commit"] == commit
        and target["platform"] == f"linux/{arch}"
        and target["images"] == images
        and target["candidate_sha256"] == candidate_sha
        and target["recovery_scope"] == "same-version",
        "Production target identity mismatch",
    )
    require(
        target.get("runner_label") == REFERENCE_RUNNERS[arch]
        and re.fullmatch(
            rf"https://github[.]com/{re.escape(REPOSITORY)}/actions/runs/[1-9][0-9]*/job/[1-9][0-9]*",
            target["target_id"],
        )
        and type(target.get("run_attempt")) is int
        and target["run_attempt"] > 0,
        "Missing or mismatched GitHub reference runner",
    )
    capacity = document(folder / "capacity.json")
    require(
        capacity["images"] == images
        and capacity["target_id"] == target["target_id"]
        and target["target_id"].strip(),
        "Different target in capacity measurement",
    )
    require(
        type(capacity["completed_operations"]) is int
        and capacity["completed_operations"] > 0,
        "Missing production workload measurement",
    )
    sample = document(folder / "monitor.json")
    require(
        sample["service"] == "koinon-chroma" and sample["alerts"] == [],
        "Production authenticated readiness or disk check failed",
    )
    disk_limit = target["disk_limit_bytes"]
    minimum_free = target["minimum_free_bytes"]
    require(
        all(
            type(v) is int
            for v in (
                disk_limit,
                minimum_free,
                sample["free_bytes"],
                sample["capacity_bytes"],
            )
        )
        and 0
        < minimum_free
        <= sample["free_bytes"]
        < sample["capacity_bytes"]
        <= disk_limit,
        "Production storage exceeded configured limits",
    )
    for role in ROLES:
        peak = capacity["peak_memory_bytes"][role]
        limit = target["memory_limit_bytes"][role]
        require(
            type(peak) is int and type(limit) is int and 0 < peak <= limit,
            f"Exceeded or missing {role} memory capacity",
        )
    fired = document(folder / "pressure.json")
    received = document(folder / "receiver.json")
    require(
        fired["service"] == "koinon-chroma"
        and fired["alerts"]
        and set(fired["alerts"])
        <= {
            "collection_unavailable",
            "disk_space_low",
            "disk_capacity_exceeds_limit",
            "disk_metric_unavailable",
        }
        and set(fired["alerts"])
        & {"collection_unavailable", "disk_space_low", "disk_capacity_exceeds_limit"}
        and received["payload"] == fired
        and received["receiver"].strip()
        and received["delivery_id"].strip()
        and received["target_id"] == target["target_id"],
        "Missing matching delivery at the production alert receiver",
    )
    before, after = [
        document(folder / name) for name in ("before.json", "restored.json")
    ]
    for measurement in (before, after):
        require(
            measurement["images"] == images
            and measurement["target_id"] == target["target_id"]
            and measurement["volume"].strip(),
            "Restore uses another candidate or target",
        )
    require(
        before["volume"] != after["volume"]
        and before["archive_sha256"] == after["archive_sha256"]
        and re.fullmatch(r"[0-9a-f]{64}", before["archive_sha256"])
        and before["records"]
        and before["records"] == after["records"]
        and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in before["records"].values()),
        "Production restore differs or reused its original volume",
    )
    observed = document(candidate / "capacity.json")
    resources = observed["resources_after_seed"]
    require(
        observed.get("separate_filesystems") is True
        and observed.get("storage_limits")
        == {"disk_limit_bytes": disk_limit, "minimum_free_bytes": minimum_free}
        and sample == observed["storage"]
        and capacity["completed_operations"]
        == observed["workload"]["completed_operations"]
        and all(
            images[role] == resources[role]["image"]
            and capacity["peak_memory_bytes"][role]
            == resources[role]["peak_memory_bytes"]
            and target["memory_limit_bytes"][role]
            == resources[role]["memory_limit_bytes"]
            for role in ROLES
        )
        and received["receiver"] == observed["delivered_to"]
        and {"delivery_id": received["delivery_id"], "payload": fired}
        in observed["receiver_receipts"],
        "Reviewed capacity or alert receipt differs from the native reference job",
    )
    for stage, measurement, volume_key in (
        ("seed", before, "data_volume"),
        ("restore", after, "restored_volume"),
    ):
        properties = read_junit(candidate / f"{stage}.junit.xml").findall(
            ".//testcase/properties/property"
        )
        records = {item.get("name"): item.get("value") for item in properties}
        require(
            set(records) == {"restart/a", "restart/b"}
            and records == measurement["records"]
            and measurement["archive_sha256"] == observed["backup_sha256"]
            and measurement["volume"] == observed[volume_key],
            "Reviewed restore differs from the native reference job",
        )
    require(
        (folder / "recovery.md").read_text().strip(),
        "Missing reviewed same-version recovery procedure",
    )


def production_gate(directory, commit, source_tree):
    review_dir = approval_path(commit)
    approval = read_approval(commit)
    result = {}
    all_images = set()
    for arch in PLATFORMS:
        folder = directory / arch
        platform_review = approval["platforms"][arch]
        expected_sha = platform_review["candidate_sha256"]
        require(
            digest(folder / "candidate.json") == expected_sha,
            "Unreviewed Chroma candidate",
        )
        manifest = document(folder / "candidate.json")
        require(
            manifest["source_commit"] == commit
            and manifest["source_tree"] == source_tree
            and manifest["platform"] == f"linux/{arch}"
            and manifest["run_id"] == approval["run_id"]
            and manifest["run_attempt"] == approval["run_attempt"]
            and set(manifest["files"]) == FILES,
            "Source, platform or evidence inventory mismatch",
        )
        paths = list(folder.rglob("*"))
        require(
            not any(path.is_symlink() for path in paths)
            and {
                path.relative_to(folder).as_posix() for path in paths if path.is_file()
            }
            == FILES | {"candidate.json"},
            "Unexpected native artifact contents",
        )
        for name, expected in manifest["files"].items():
            require(
                digest(folder / name) == expected,
                f"Frozen Chroma evidence changed: {name}",
            )
        images = read_operations(folder, arch, commit)
        require(
            not (all_images & set(images.values())),
            "Docker images reused across architectures",
        )
        all_images.update(images.values())
        findings = set()
        for role, image in images.items():
            config_id = image_identity(folder, role, arch, image)
            findings.update(
                (role, *row) for row in check_scan(folder, role, arch, image, config_id)
            )
        build_dir = folder / "build-evidence"
        hashes = build_hashes(folder)
        require(
            hashes["Cargo.lock"] == digest(build_dir / "Cargo.lock")
            and hashes["/export/chroma"] == manifest["binary_sha256"],
            "Chroma build inputs differ",
        )
        packages = tomllib.loads((build_dir / "Cargo.lock").read_text())["package"]
        compiled = (build_dir / "compiled-packages.txt").read_text()
        archives = (build_dir / "native-archives.sha256").read_text()
        require(
            packages
            and "chroma" in compiled
            and "hnsw" in compiled
            and "libsqlite3" in compiled
            and "libsqlite3.a" in archives
            and "hnsw" in archives
            and (build_dir / "sqlite-source-id.txt").read_text().strip(),
            "Incomplete Rust/native inventory",
        )
        source_scan = document(folder / "chroma.source-trivy.json")
        require(
            source_scan.get("SchemaVersion") == 2
            and any(
                row.get("Type") == "cargo"
                and row.get("Class") == "lang-pkgs"
                and Path(row["Target"]).name == "Cargo.lock"
                for row in source_scan["Results"]
            ),
            "Missing Chroma Cargo advisory scan",
        )
        findings.update(("cargo", *row) for row in advisories(source_scan))
        reviewed = review_dir / arch
        security = document(reviewed / "security.json")
        require(
            security["candidate_sha256"] == expected_sha
            and security["source_commit"] == commit
            and security["images"] == images
            and security["platform"] == f"linux/{arch}",
            "Security review covers a different candidate",
        )
        review_findings(security["dispositions"], findings)
        check_target(reviewed, folder, images, arch, commit, expected_sha)
        result[arch] = {
            "images": images,
            "candidate_sha256": expected_sha,
            "review": {name: digest(reviewed / name) for name in REVIEW_FILES},
        }
    return {
        "source_commit": commit,
        "status": "passed",
        "run_id": approval["run_id"],
        "run_attempt": approval["run_attempt"],
        "platforms": result,
    }


def retain_reviews(directory, commit, gate):
    review_dir = approval_path(commit)
    # Copy only the reviewed files into release evidence after both platforms pass.
    for arch, platform in gate["platforms"].items():
        output = directory / arch / "review"
        output.mkdir()
        for name in platform["review"]:
            shutil.copyfile(review_dir / arch / name, output / name)
    shutil.copyfile(review_dir / "approval.json", directory / "approval.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("collect", "fetch"))
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--directory", required=True, type=Path)
    parser.add_argument("--arch", choices=PLATFORMS)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    if args.operation == "collect":
        require(
            args.arch in PLATFORMS and args.export,
            "Native platform and export directory required",
        )
        collect(
            args.directory,
            args.arch,
            args.commit,
            int(os.environ["GITHUB_RUN_ID"]),
            int(os.environ["GITHUB_RUN_ATTEMPT"]),
            args.export,
            args.source,
        )
    else:
        fetch(args.source, args.commit, args.directory)


if __name__ == "__main__":
    main()
