# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""The Docker fixture must release its container before releasing its image."""

import subprocess
import sys
from contextlib import contextmanager
from unittest.mock import Mock

import boto3
import pytest

from .conftest import minio


def test_teardown_releases_its_container_and_image(monkeypatch):
    instance = "owned-container"
    images = set()
    containers = {}
    stopped = set()
    auto_remove = set()
    monkeypatch.delenv("FLYQUERY_TEST_MINIO_IMAGE", raising=False)
    monkeypatch.setattr(boto3, "client", Mock())

    def output(args, **kwargs):
        if args[1] == "run":
            containers[instance] = args[-3]
            if "--rm" in args:
                auto_remove.add(instance)
            return instance
        assert args[1:] == ["port", instance, "9000/tcp"]
        return "127.0.0.1:10000"

    def run(args, **kwargs):
        if args[1] == "build":
            images.add(args[args.index("--tag") + 1])
        elif args[1] == "stop":
            assert args[-1] in containers
            stopped.add(args[-1])
            if args[-1] in auto_remove and auto_remove_immediately:
                del containers[args[-1]]
        elif args[1:3] == ["container", "rm"]:
            assert args[-1] in stopped
            assert "--volumes" in args
            del containers[args[-1]]
        elif args[1:3] == ["image", "rm"]:
            if args[-1] in containers.values():
                raise subprocess.CalledProcessError(1, args, stderr="container still owns image")
            images.remove(args[-1])
        else:
            pytest.fail(f"unexpected Docker operation {args}")

    monkeypatch.setattr(subprocess, "check_output", output)
    monkeypatch.setattr(subprocess, "run", run)
    # Docker may acknowledge stop before or after automatic removal finishes.
    for auto_remove_immediately in (True, False):
        error = None
        try:
            with contextmanager(minio.__wrapped__)():
                assert len(images) == len(containers) == 1
        except subprocess.CalledProcessError as exc:
            error = exc.stderr
        assert error is None, f"auto_remove_immediately={auto_remove_immediately}: {error}"
        assert not containers
        assert not images


def test_image_cleanup_reports_the_docker_error(monkeypatch, capfd):
    real_run = subprocess.run
    monkeypatch.delenv("FLYQUERY_TEST_MINIO_IMAGE", raising=False)
    monkeypatch.setattr(boto3, "client", Mock())
    monkeypatch.setattr(
        subprocess,
        "check_output",
        lambda args, **kwargs: "instance" if args[1] == "run" else "127.0.0.1:10000",
    )

    def run(args, **kwargs):
        if args[1:3] == ["image", "rm"]:
            return real_run(
                [sys.executable, "-c", "import sys; sys.exit('Docker daemon removal failed')"],
                **kwargs,
            )

    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(subprocess.CalledProcessError), contextmanager(minio.__wrapped__)():
        pass
    assert "Docker daemon removal failed" in capfd.readouterr().err
