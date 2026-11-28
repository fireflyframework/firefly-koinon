# Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0
"""Native Docker admission, exact-image binding, and production target evidence."""

import hashlib
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree

import chroma_release as release
import package_release
from hosted_release import (
    REQUIRED_GATES,
    finalize,
    validate_gate_receipts,
    validate_source_runs,
)

COMMIT = "a" * 40
TREE = "c" * 40


def write(folder, name, value):
    path = folder / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(value))
    return path


def sha(value):
    return hashlib.sha256(value).hexdigest()


def docker_image(folder, role, arch):
    layer = role.encode()
    config = json.dumps(
        {
            "os": "linux",
            "architecture": arch,
            "rootfs": {"diff_ids": ["sha256:" + sha(layer)]},
        }
    ).encode()
    image_id = "sha256:" + sha(config)
    with tarfile.open(folder / f"{role}.tar", "w") as archive:
        for name, data in {
            "manifest.json": json.dumps(
                [{"Layers": ["layer"], "Config": "config"}]
            ).encode(),
            "layer": layer,
            "config": config,
        }.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    write(
        folder,
        f"{role}.build.json",
        {
            "containerimage.digest": image_id,
            "buildx.build.provenance": {
                "buildType": "https://mobyproject.org/buildkit@v1"
            },
        },
    )
    write(
        folder,
        f"{role}.inspect.json",
        [{"Architecture": arch, "Os": "linux", "Id": image_id}],
    )
    write(
        folder,
        f"{role}.trivy.json",
        {
            "SchemaVersion": 2,
            "ArtifactType": "container_image",
            "Metadata": {
                "ImageID": image_id,
                "ImageConfig": {"architecture": arch, "os": "linux"},
                "OS": {"Family": "debian"},
            },
            "Results": [
                {
                    "Type": "debian",
                    "Class": "os-pkgs",
                    "Target": "debian:runtime",
                    "Packages": [{"Name": "apt", "Version": "3"}],
                }
            ],
        },
    )
    write(
        folder,
        f"{role}.sbom.json",
        {
            "bomFormat": "CycloneDX",
            "metadata": {
                "component": {"type": "container", "name": role, "version": image_id}
            },
            "components": [{"purl": "pkg:deb/debian/apt@3"}],
        },
    )
    return image_id


def native_candidate(folder, arch):
    folder.mkdir(parents=True)
    images = {role: docker_image(folder, role, arch) for role in ("chroma", "ingress")}
    operations = {}
    for stage, names in release.CASES.items():
        suite = ElementTree.Element("testsuite")
        for name in names:
            case = ElementTree.SubElement(suite, "testcase", name=name)
            if stage in release.PRODUCT_MODULES:
                case.set("classname", release.PRODUCT_MODULES[stage])
            if stage in ("seed", "restore"):
                props = ElementTree.SubElement(case, "properties")
                for key in ("restart/a", "restart/b"):
                    ElementTree.SubElement(
                        props, "property", name=key, value=sha(key.encode())
                    )
        name = f"{stage}.junit.xml"
        ElementTree.ElementTree(suite).write(folder / name)
        operations[stage] = {"exit_code": 0, "junit": name}
        if stage in release.PRODUCT_MODULES:
            operations[stage]["images"] = images.copy()
    write(
        folder,
        "operations.json",
        {
            "schema_version": 1,
            "source_commit": COMMIT,
            "platform": f"linux/{arch}",
            "daemon_arch": arch,
            "execution": "native",
            "source_tree_clean": True,
            "images": images,
            "operations": operations,
        },
    )
    (folder / "rollback.junit.xml").write_bytes(
        (folder / "restore.junit.xml").read_bytes()
    )
    write(
        folder,
        "capacity.json",
        {
            "rollback": {
                "restored_original_volume": True,
                "junit": "rollback.junit.xml",
            },
            "storage": {
                "capacity_bytes": 45000,
                "free_bytes": 35000,
                "service": "koinon-chroma",
                "alerts": [],
            },
            "alerts_received": [
                {"alerts": ["disk_space_low"]},
                {"alerts": ["collection_unavailable"]},
            ],
            "separate_filesystems": True,
            "storage_limits": {"disk_limit_bytes": 50000, "minimum_free_bytes": 25000},
            "data_volume": "original",
            "restored_volume": "new",
            "delivered_to": "test-receiver",
            "workload": {"completed_operations": 24},
            "resources_after_seed": {
                role: {
                    "image": images[role],
                    "memory_limit_bytes": limit,
                    "peak_memory_bytes": peak,
                }
                for role, limit, peak in (("chroma", 500, 400), ("ingress", 100, 50))
            },
            "receiver_receipts": [
                {
                    "delivery_id": "receipt-19",
                    "payload": {
                        "service": "koinon-chroma",
                        "alerts": ["collection_unavailable"],
                        "capacity_bytes": 45000,
                        "free_bytes": 35000,
                    },
                }
            ],
            "bytes_backed_up": 4096,
            "backup_sha256": sha(b"backup"),
        },
    )
    build = folder / "build-evidence"
    build.mkdir()
    for name in ("elf.txt", "ldd.txt", "sqlite-source-id.txt", "compiler.txt"):
        (build / name).write_text(name)
    (build / "Cargo.lock").write_text(
        '[[package]]\nname = "chroma-cli"\nversion = "1.4.4"\n'
    )
    (build / "compiled-packages.txt").write_text(
        "chroma-cli\nhnswlib\nlibsqlite3-sys\n"
    )
    (build / "native-archives.sha256").write_text(
        "f" * 64 + "  libsqlite3.a\n" + "a" * 64 + "  libhnsw.a\n"
    )
    (build / "build.sha256").write_text(
        f"{release.digest(build / 'Cargo.lock')}  Cargo.lock\n{sha(arch.encode())}  /export/chroma\n"
    )
    write(
        folder,
        "chroma.source-trivy.json",
        {
            "SchemaVersion": 2,
            "Results": [
                {"Class": "lang-pkgs", "Type": "cargo", "Target": "Cargo.lock"}
            ],
        },
    )
    write(folder, "disposition.json", {"images": images})
    write(
        folder,
        "candidate.json",
        {
            "source_commit": COMMIT,
            "run_id": 31,
            "run_attempt": 2,
            "platform": f"linux/{arch}",
            "binary_sha256": sha(arch.encode()),
            "source_tree": TREE,
            "files": {name: release.digest(folder / name) for name in release.FILES},
        },
    )
    return images


def reviewed_target(folder, images, arch, candidate):
    job_id = 57 if arch == "amd64" else 58
    target_id = f"https://github.com/{release.REPOSITORY}/actions/runs/31/job/{job_id}"
    identity = {
        "images": images,
        "source_commit": COMMIT,
        "platform": f"linux/{arch}",
        "candidate_sha256": candidate,
    }
    write(folder, "security.json", identity | {"dispositions": []})
    write(
        folder,
        "target.json",
        identity
        | {
            "target_id": target_id,
            "runner_label": "ubuntu-24.04" if arch == "amd64" else "ubuntu-24.04-arm",
            "run_attempt": 2,
            "recovery_scope": "same-version",
            "memory_limit_bytes": {"chroma": 500, "ingress": 100},
            "disk_limit_bytes": 50000,
            "minimum_free_bytes": 25000,
        },
    )
    write(
        folder,
        "monitor.json",
        {
            "service": "koinon-chroma",
            "alerts": [],
            "capacity_bytes": 45000,
            "free_bytes": 35000,
        },
    )
    fired = {
        "service": "koinon-chroma",
        "alerts": ["collection_unavailable"],
        "capacity_bytes": 45000,
        "free_bytes": 35000,
    }
    write(folder, "pressure.json", fired)
    write(
        folder,
        "receiver.json",
        {
            "payload": fired,
            "receiver": "test-receiver",
            "delivery_id": "receipt-19",
            "target_id": target_id,
        },
    )
    write(
        folder,
        "capacity.json",
        {
            "images": images,
            "target_id": target_id,
            "completed_operations": 24,
            "peak_memory_bytes": {"chroma": 400, "ingress": 50},
        },
    )
    backup = {
        "images": images,
        "target_id": target_id,
        "volume": "original",
        "archive_sha256": sha(b"backup"),
        "records": {key: sha(key.encode()) for key in ("restart/a", "restart/b")},
    }
    write(folder, "before.json", backup)
    write(folder, "restored.json", backup | {"volume": "new"})
    (folder / "recovery.md").write_text("Restore the cold backup on a fresh volume.")


class ChromaPolicyTests(unittest.TestCase):
    def test_new_history_requires_chroma_even_if_version_or_recipes_are_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", temp, *args], text=True
                ).strip()

            git("init", "--quiet")

            def commit():
                git(
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "--allow-empty",
                    "--quiet",
                    "-m",
                    "fixture",
                )
                return git("rev-parse", "HEAD")

            old, last, next_commit = commit(), commit(), commit()
            with patch.object(package_release, "RELEASE_26_11_12", last):
                self.assertFalse(
                    package_release.requires_post_26_11_12_checks(temp, old)
                )
                self.assertFalse(
                    package_release.requires_post_26_11_12_checks(temp, last)
                )
                self.assertTrue(
                    package_release.requires_post_26_11_12_checks(temp, next_commit)
                )

                # A newer source checkout without the Canon workflow must still provide its result.
                def historic_rows(commit):
                    return [
                        dict(
                            name=name,
                            head_sha=commit,
                            event="push",
                            status="completed",
                            conclusion="success",
                            run_number=1,
                            run_attempt=1,
                        )
                        for name in (
                            "Product",
                            "Headless SDKs",
                            "Integrations",
                            "Documentation",
                        )
                    ]

                validate_source_runs(historic_rows(last), temp, last)
                with self.assertRaisesRegex(ValueError, "Canon Java SDK"):
                    validate_source_runs(historic_rows(next_commit), temp, next_commit)
                # Exercise the normal CLI implementation before it creates any assets.
                args = SimpleNamespace(
                    source=Path(temp),
                    commit=next_commit,
                    version="26.11.12",
                    delivery=Path(temp) / "release",
                )
                with self.assertRaisesRegex(ValueError, "approval.json"):
                    finalize(args)
                self.assertFalse(args.delivery.exists())

                with self.assertRaises(RuntimeError):
                    package_release.requires_post_26_11_12_checks(temp, "f" * 40)

    def test_historical_receipts_are_insufficient_for_a_production_release(self):
        gates = {
            name: {"source_commit": COMMIT, "status": "passed"}
            for name in REQUIRED_GATES
        }
        validate_gate_receipts(gates, COMMIT)
        with self.assertRaises(ValueError):
            validate_gate_receipts(gates, COMMIT, production_chroma=True)


class ChromaEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup((temp := tempfile.TemporaryDirectory()).cleanup)
        root = Path(temp.name)
        self.review, self.candidates = root / "review", root / "candidates"
        self.platforms = {}
        for arch in release.PLATFORMS:
            folder = self.candidates / arch
            images = native_candidate(folder, arch)
            candidate = release.digest(folder / "candidate.json")
            reviewed_target(self.review / arch, images, arch, candidate)
            self.platforms[arch] = {"candidate_sha256": candidate}
        write(
            self.review,
            "approval.json",
            {
                "source_commit": COMMIT,
                "run_id": 31,
                "run_attempt": 2,
                "platforms": self.platforms,
            },
        )
        self.enterContext(
            patch.object(release, "approval_path", return_value=self.review)
        )

    def test_admits_both_images_and_binds_the_reviewed_bytes_to_the_release(self):
        result = release.production_gate(self.candidates, COMMIT, TREE)
        self.assertEqual(result, release.production_gate(self.candidates, COMMIT, TREE))
        release.retain_reviews(self.candidates, COMMIT, result)
        self.assertEqual(set(result["platforms"]), {"amd64", "arm64"})
        self.assertNotEqual(
            result["platforms"]["amd64"]["images"],
            result["platforms"]["arm64"]["images"],
        )
        for arch in release.PLATFORMS:
            folder = self.candidates / arch
            for name, digest in result["platforms"][arch]["review"].items():
                self.assertEqual(release.digest(folder / "review" / name), digest)

    def test_another_frozen_tree_cannot_supply_the_release_images(self):
        with self.assertRaisesRegex(ValueError, "Source, platform"):
            release.production_gate(self.candidates, COMMIT, "d" * 40)

    def test_missing_second_platform_cannot_qualify(self):
        (self.candidates / "arm64/candidate.json").unlink()
        with self.assertRaisesRegex(ValueError, "regular file"):
            release.production_gate(self.candidates, COMMIT, TREE)

    def test_tampered_archived_image_blocks_qualification(self):
        with (self.candidates / "amd64/ingress.tar").open("ab") as archive:
            archive.write(b"tamper")
        with self.assertRaisesRegex(ValueError, "ingress.tar"):
            release.production_gate(self.candidates, COMMIT, TREE)

    def test_native_source_identity_includes_the_backend_used_by_folder_acceptance(
        self,
    ):
        root = Path(__file__).resolve().parents[3]
        with patch.object(sys, "path", [str(root / "deploy/chroma"), *sys.path]):
            import qualify

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            subprocess.run(["git", "init", "-q", repo], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    repo,
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "--allow-empty",
                    "-qm",
                    "fixture",
                ],
                check=True,
            )
            with patch.object(qualify, "ROOT", repo):
                commit, clean = qualify.source_state()
                self.assertTrue(clean)
                (repo / "backend").mkdir()
                (repo / "backend/pyproject.toml").write_text("[project]\n")
                self.assertEqual(qualify.source_state(), (commit, False))

    def test_native_candidate_requires_mounted_product_projection_evidence(self):
        folder = self.candidates / "arm64"
        report = release.document(folder / "operations.json")
        for stage in (
            "projection_search",
            "projection_promotion",
            "projection_recovery",
            "projection_retirement",
            "mixed_folder",
        ):
            with self.subTest(stage=stage):
                incomplete = dict(report["operations"])
                incomplete.pop(stage, None)
                write(folder, "operations.json", report | {"operations": incomplete})
                with self.assertRaisesRegex(
                    ValueError, "Incomplete Chroma runtime stages"
                ):
                    release.read_operations(folder, "arm64", COMMIT)

    def test_product_stage_cannot_substitute_a_different_running_image(self):
        folder = self.candidates / "amd64"
        report = release.document(folder / "operations.json")
        report["operations"]["mixed_folder"]["images"]["chroma"] = "sha256:" + "f" * 64
        write(folder, "operations.json", report)
        with self.assertRaisesRegex(ValueError, "Product test image mismatch"):
            release.read_operations(folder, "amd64", COMMIT)

    def test_product_evidence_rejects_a_different_module_and_a_skipped_case(self):
        path = self.candidates / "arm64/projection_search.junit.xml"
        original = path.read_bytes()
        for changed_module in (True, False):
            with self.subTest(changed_module=changed_module):
                xml = ElementTree.fromstring(original)
                case = xml.find(".//testcase")
                if changed_module:
                    case.set("classname", "tests.unit.test_search")
                else:
                    ElementTree.SubElement(case, "skipped")
                ElementTree.ElementTree(xml).write(path)
                with self.assertRaisesRegex(
                    ValueError, "Required tests missing, skipped or failed"
                ):
                    release.check_junit(path, "projection_search")

    def test_skips_native_platform_mismatch_and_wrong_source_fail(self):
        folder = self.candidates / "arm64"
        data = release.document(folder / "operations.json")
        for changed in (
            {"execution": "emulated"},
            {"source_tree_clean": False},
            {"source_commit": "b" * 40},
            {"daemon_arch": "amd64"},
        ):
            write(folder, "operations.json", data | changed)
            with self.assertRaisesRegex(ValueError, "identity mismatch"):
                release.read_operations(folder, "arm64", COMMIT)
        write(folder, "operations.json", data)
        path = folder / "restore.junit.xml"
        xml = ElementTree.parse(path)
        ElementTree.SubElement(xml.find(".//testcase"), "skipped")
        xml.write(path)
        with self.assertRaisesRegex(ValueError, "restore"):
            release.read_operations(folder, "arm64", COMMIT)

    def test_scans_and_image_must_describe_the_same_docker_config_and_arch(self):
        folder = self.candidates / "arm64"
        images = release.read_operations(folder, "arm64", COMMIT)
        with self.assertRaisesRegex(ValueError, "OS scan"):
            release.check_scan(
                folder, "chroma", "arm64", images["chroma"], images["ingress"]
            )
        with self.assertRaisesRegex(ValueError, "different platform"):
            release.image_identity(folder, "chroma", "amd64", images["chroma"])

    def test_hosted_junit_accepts_only_plain_bounded_regular_files(self):
        folder = self.candidates / "amd64"
        path = folder / "rollback.junit.xml"
        data = path.read_bytes()
        for prefix in (b"<!DOCTYPE testsuite>", b" " * (1024 * 1024)):
            with self.subTest(prefix_length=len(prefix)):
                path.write_bytes(prefix + data)
                with self.assertRaises(ValueError):
                    release.check_junit(path, "rollback")
        path.unlink()
        path.symlink_to(folder / "restore.junit.xml")
        with self.assertRaises(ValueError):
            release.check_junit(path, "rollback")

    def test_candidate_requires_original_volume_rollback_and_its_passing_test(self):
        folder = self.candidates / "amd64"
        result = folder / "rollback.junit.xml"
        result.write_text("<testsuite/>")
        with self.assertRaisesRegex(ValueError, "rollback"):
            release.read_operations(folder, "amd64", COMMIT)
        result.write_bytes((folder / "restore.junit.xml").read_bytes())
        capacity = release.document(folder / "capacity.json")
        capacity["rollback"]["restored_original_volume"] = False
        write(folder, "capacity.json", capacity)
        with self.assertRaisesRegex(ValueError, "rollback"):
            release.read_operations(folder, "amd64", COMMIT)

    def test_incomplete_os_inventory_cannot_count_as_a_clean_scan(self):
        folder = self.candidates / "arm64"
        report = release.document(folder / "chroma.trivy.json")
        report["Results"][0]["Packages"] = []
        write(folder, "chroma.trivy.json", report)
        image = release.read_operations(folder, "arm64", COMMIT)["chroma"]
        with self.assertRaisesRegex(ValueError, "OS scan"):
            release.check_scan(folder, "chroma", "arm64", image, image)

    def test_changed_layer_fails_even_with_original_architecture_and_config(self):
        folder = self.candidates / "amd64"
        tar = folder / "ingress.tar"
        with tarfile.open(tar) as contents:
            offset = contents.getmember("layer").offset_data
        with tar.open("r+b") as stream:
            stream.seek(offset)
            stream.write(b"X")
        image = release.read_operations(folder, "amd64", COMMIT)["ingress"]
        with self.assertRaisesRegex(ValueError, "layer differs"):
            release.image_identity(folder, "ingress", "amd64", image)

    def test_security_review_cannot_drop_findings_or_approve_stale_packages(self):
        row = {
            "scan": "chroma",
            "target": "debian",
            "advisory": "CVE-2025-1234",
            "package_id": "example@1",
            "version": "1",
            "disposition": "not_affected",
            "rationale": "The affected feature was excluded by the build.",
            "reference": "https://example.org/decisions/34",
        }
        finding = {("chroma", "debian", "CVE-2025-1234", "example@1", "1")}
        release.review_findings([row], finding)
        for reviews in ([], [row | {"version": "2"}], [row | {"rationale": ""}]):
            with self.assertRaises(ValueError):
                release.review_findings(reviews, finding)

    def test_hosted_job_matches_the_reviewed_attempt_platform_and_url(self):
        target = release.document(self.review / "amd64" / "target.json")
        job = {
            "name": "Chroma reference (amd64)",
            "conclusion": "success",
            "html_url": target["target_id"],
            "labels": ["ubuntu-24.04"],
        }
        release.validate_reference_job([job], "amd64", target, 2)
        for change in (
            {"labels": ["self-hosted", "ubuntu-24.04"]},
            {"conclusion": "failure"},
            {"name": "Other job"},
            {"html_url": "https://example.org/job/7"},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                release.validate_reference_job([job | change], "amd64", target, 2)
        with self.assertRaises(ValueError):
            release.validate_reference_job([job], "amd64", target, 3)

    def test_consistent_review_cannot_replace_the_observed_receiver_receipt(self):
        folder = self.review / "amd64"
        receiver = release.document(folder / "receiver.json")
        write(folder, "receiver.json", receiver | {"delivery_id": "different-delivery"})
        with self.assertRaisesRegex(ValueError, "native reference job"):
            release.production_gate(self.candidates, COMMIT, TREE)

    def test_other_github_runner_cannot_qualify_the_reference_target(self):
        folder = self.review / "arm64"
        target = release.document(folder / "target.json")
        write(folder, "target.json", target | {"runner_label": "ubuntu-24.04"})
        with self.assertRaisesRegex(ValueError, "reference runner"):
            release.production_gate(self.candidates, COMMIT, TREE)

    def test_trigger_without_receiver_confirmation_blocks(self):
        folder = self.review / "amd64"
        receiver = release.document(folder / "receiver.json")
        receiver["payload"]["alerts"] = []
        write(folder, "receiver.json", receiver)
        with self.assertRaisesRegex(ValueError, "alert receiver"):
            release.production_gate(self.candidates, COMMIT, TREE)

    def test_excess_capacity_and_changed_restore_block(self):
        folder = self.review / "amd64"
        data = release.document(folder / "capacity.json")
        write(
            folder,
            "capacity.json",
            data | {"peak_memory_bytes": {"chroma": 501, "ingress": 50}},
        )
        with self.assertRaisesRegex(ValueError, "memory capacity"):
            release.production_gate(self.candidates, COMMIT, TREE)
        write(folder, "capacity.json", data)
        restored = release.document(folder / "restored.json")
        write(
            folder, "restored.json", restored | {"records": {"sample": sha(b"changed")}}
        )
        with self.assertRaisesRegex(ValueError, "restore differs"):
            release.production_gate(self.candidates, COMMIT, TREE)
