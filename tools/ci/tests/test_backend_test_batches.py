# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
import subprocess
import sys
from pathlib import Path

import pytest

DRIVER = Path(__file__).resolve().parents[1] / "run_backend_test_batches.py"


def run_driver(directory):
    return subprocess.run(
        [sys.executable, str(DRIVER), "--max-cases", "2"],
        cwd=directory,
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize("fail", [True, False])
def test_batches_run_whole_files_once_and_propagate_outcomes(tmp_path, fail):
    (tmp_path / "test_first.py").write_text(
        "import os, pytest\nfrom pathlib import Path\n"
        "@pytest.mark.parametrize('case', [1, 2])\ndef test_first(case):\n"
        "    with Path('first').open('a') as log: log.write(f'{os.getpid()} {case}\\n')\n"
        f"    assert case != 2 or {not fail}\n"
    )
    (tmp_path / "test_last.py").write_text(
        "import os, pytest\nfrom pathlib import Path\n"
        "def test_skipped(): pytest.skip('provider unavailable')\n"
        "def test_last(): Path('last').write_text(str(os.getpid()))\n"
    )
    result = run_driver(tmp_path)
    assert result.returncode == (1 if fail else 0), result.stdout + result.stderr
    first = [line.split() for line in (tmp_path / "first").read_text().splitlines()]
    assert [case for _, case in first] == ["1", "2"]
    assert first[0][0] == first[1][0] != (tmp_path / "last").read_text()
    assert "provider unavailable" in result.stdout


def test_empty_collection_returns_pytest_exit_code(tmp_path):
    assert run_driver(tmp_path).returncode == pytest.ExitCode.NO_TESTS_COLLECTED


def test_collection_drift_stops_before_any_test_runs(tmp_path):
    (tmp_path / "test_changing.py").write_text(
        "from pathlib import Path\n"
        "def test_stable(): Path('ran').touch()\n"
        "if not Path('collected').exists():\n"
        "    def test_first_collection_only(): pass\n"
        "Path('collected').touch()\n"
    )
    result = run_driver(tmp_path)
    assert result.returncode != 0
    assert "collection changed" in result.stderr.lower()
    assert not (tmp_path / "ran").exists()


def test_duplicate_node_ids_fail_before_execution(tmp_path):
    (tmp_path / "test_case.py").write_text("def test_case(): assert False\n")
    (tmp_path / "conftest.py").write_text(
        "def pytest_collection_modifyitems(items): items.append(items[0])\n"
    )
    result = run_driver(tmp_path)
    assert result.returncode != 0
    assert "unique test IDs" in result.stderr


def test_collected_but_unexecuted_batch_fails(tmp_path):
    (tmp_path / "test_case.py").write_text("def test_case(): assert False\n")
    (tmp_path / "conftest.py").write_text("def pytest_runtestloop(session): return True\n")
    result = run_driver(tmp_path)
    assert result.returncode == pytest.ExitCode.TESTS_FAILED
    assert "did not cover the collected batch" in result.stderr
