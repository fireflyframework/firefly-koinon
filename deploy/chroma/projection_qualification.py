# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Run product journeys with the native Chroma candidate and owned test services."""

import os
import subprocess
from xml.etree import ElementTree

from deployment import compose, docker

CANON = "packages/canon"
SUITES = {
    "projection_search": (
        CANON,
        "tests/integration/test_projection_search.py",
        (
            "test_public_search_selects_current_generations_and_rejects_incomplete_reads",
        ),
    ),
    "projection_promotion": (
        CANON,
        "tests/integration/test_projection_promotion.py",
        ("test_restart_reuses_output_and_rechecks_committed_generation",),
    ),
    "projection_recovery": (
        CANON,
        "tests/integration/test_projection_recovery.py",
        (
            "test_differently_timed_restores_and_same_uuid_cannot_reuse_remote_or_sql_receipts",
            "test_bootstrap_rechecks_workspace_completeness_and_operator_epoch_at_cutover",
        ),
    ),
    "projection_retirement": (
        CANON,
        "tests/integration/test_projection_retirement.py",
        (
            "test_runtime_cannot_release_retained_generations",
            "test_retirement_requires_explicit_release_and_resumes_an_interrupted_delete",
            "test_pending_replay_keeps_its_predecessor_generation",
            "test_deleted_source_generation_respects_existing_readers_and_retention",
            "test_operator_retires_a_preexisting_orphan_by_exact_generation",
        ),
    ),
    "mixed_folder": (
        "backend",
        "tests/integrations/content_sources/test_folder_sync_execution_postgres.py",
        (
            "test_one_folder_publishes_real_pdf_and_workbook_and_recovers_without_reprocessing[chroma-mixed-postgres]",
        ),
    ),
}


def exercise_projection(root, python, output, environment, server, ingress):
    if not environment.get("KOINON_CONTENT_SOURCES_TEST_PG_URL"):
        raise ValueError("Product qualification requires an owned PostgreSQL service")
    environment = {
        **environment,
        "KOINON_PROJECTION_SEARCH_RUNTIME": environment["KOINON_CHROMA_RUNTIME_CONFIG"],
        "KOINON_RECOVERY_CHROMA_IMAGE": server,
        "KOINON_RECOVERY_INGRESS_IMAGE": ingress,
        "PYTHONPATH": os.pathsep.join(
            (str(root / "backend/src"), environment["PYTHONPATH"])
        ),
    }
    operations = {}
    for stage, (component, module, tests) in SUITES.items():
        report = output / f"{stage}.junit.xml"
        subprocess.run(
            [
                python,
                "-m",
                "pytest",
                "-p",
                "no:cacheprovider",
                "-q",
                "--tb=short",
                "--rootdir=.",
                "-o",
                "addopts=",
                "-o",
                "asyncio_mode=auto",
                "-o",
                "junit_family=xunit1",
                "--junitxml",
                str(report),
                *(f"{module}::{test}" for test in tests),
            ],
            cwd=root / component,
            env=environment,
            check=True,
        )
        cases = ElementTree.parse(report).findall(".//testcase")
        if not cases or any(case.find("skipped") is not None for case in cases):
            raise RuntimeError(f"Mandatory product tests did not run: {stage}")
        images = {}
        for role in ("chroma", "ingress"):
            container = compose(
                "ps", "-q", role, capture_output=True, text=True
            ).stdout.strip()
            images[role] = docker(
                "inspect",
                "--format",
                "{{.Image}}",
                container,
                capture_output=True,
                text=True,
            ).stdout.strip()
        operations[stage] = {"exit_code": 0, "junit": report.name, "images": images}
    return operations
