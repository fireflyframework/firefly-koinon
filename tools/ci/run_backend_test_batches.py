# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Run the backend pytest suite sequentially in file-aligned, fresh processes."""

import argparse
import json
import subprocess
import sys
import tempfile
from itertools import groupby
from pathlib import Path

import pytest


def file_batches(nodes, limit):
    """Preserve pytest order and fixture lifetimes within each file."""
    start = stop = 0
    for filename, items in groupby(nodes, key=lambda node: node.split("::", 1)[0]):
        size = sum(1 for _ in items)
        if size > limit:
            raise ValueError(f"{filename} has {size} tests, exceeding the per-process limit of {limit}")
        if stop - start + size > limit:
            yield start, stop
            start = stop
        stop += size
    if stop > start:
        yield start, stop


class Inventory:
    def __init__(self, path):
        self.path = path

    def pytest_collection_finish(self, session):
        self.path.write_text(json.dumps([item.nodeid for item in session.items]))


class Batch:
    def __init__(self, reference, start, stop):
        self.reference = reference
        self.start = start
        self.stop = stop
        self.finished = []

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_collection_modifyitems(self, items):
        # Run after pytest's own filters and plugins. Some backend fixtures import
        # modules from other test directories that the original collection loads.
        yield
        if [item.nodeid for item in items] != self.reference:
            raise pytest.UsageError("Backend test collection changed between discovery and execution")
        items[:] = items[self.start : self.stop]

    def pytest_runtest_logfinish(self, nodeid):
        self.finished.append(nodeid)

    def pytest_collection_finish(self, session):
        if [item.nodeid for item in session.items] != self.reference[self.start : self.stop]:
            raise pytest.UsageError("Backend batch collection changed after selecting its files")

    def pytest_sessionfinish(self, session, exitstatus):
        if (
            exitstatus == pytest.ExitCode.OK
            and not session.config.option.collectonly
            and self.finished != self.reference[self.start : self.stop]
        ):
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
            print("Backend test execution did not cover the collected batch", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-cases", type=int, default=128)
    parser.add_argument("--collect-only", action="store_true", help="verify batches without running tests")
    internal = parser.add_mutually_exclusive_group()
    internal.add_argument("--inventory", type=Path, help=argparse.SUPPRESS)
    internal.add_argument("--batch", nargs=3, metavar=("REFERENCE", "START", "STOP"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.max_cases < 1:
        parser.error("--max-cases must be positive")
    sys.path.insert(0, str(Path.cwd()))  # Match python -m pytest.
    if args.inventory:
        return pytest.main(["--collect-only", "-qqq", "-rs"], plugins=[Inventory(args.inventory)])
    if args.batch:
        path, start, stop = args.batch
        batch = Batch(json.loads(Path(path).read_text()), int(start), int(stop))
        options = ["--collect-only", "-qqq"] if args.collect_only else ["-q", "-rfEs"]
        return pytest.main(options, plugins=[batch])

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "collection.json"
        command = [sys.executable, str(Path(__file__).resolve())]
        status = subprocess.run([*command, "--inventory", str(path)], check=False).returncode
        if status:
            return status
        nodes = json.loads(path.read_text())
        if not nodes or len(set(nodes)) != len(nodes):
            parser.error("expected a nonempty pytest collection of unique test IDs")
        try:
            batches = list(file_batches(nodes, args.max_cases))
        except ValueError as error:
            parser.error(str(error))
        print(f"Collected {len(nodes)} tests in {len(batches)} file-aligned batches", flush=True)
        for number, (start, stop) in enumerate(batches, 1):
            print(f"Batch {number}/{len(batches)}: {stop - start} tests", flush=True)
            options = ["--collect-only"] if args.collect_only else []
            child = [*command, *options, "--batch", str(path), str(start), str(stop)]
            code = subprocess.run(child, check=False).returncode
            if code == pytest.ExitCode.TESTS_FAILED:
                status = code
            elif code:
                return code
        return status


if __name__ == "__main__":
    raise SystemExit(main())
