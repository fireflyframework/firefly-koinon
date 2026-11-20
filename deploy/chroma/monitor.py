# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Run from the Docker host scheduler to notify on readiness or storage pressure."""

import argparse
import json
import subprocess
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from deployment import compose, disk_bytes


def observe(minimum_free, maximum_capacity):
    issues = []
    try:
        compose(
            "exec",
            "-T",
            "ingress",
            "sh",
            "/tls/ready.sh",
            capture_output=True,
            timeout=10,
        )
    except (subprocess.SubprocessError, OSError):
        issues.append("collection_unavailable")
    capacity = free = None
    try:
        usage = compose(
            "exec",
            "-T",
            "chroma",
            "df",
            "-Pk",
            "/data",
            capture_output=True,
            timeout=10,
        )
        capacity, free = disk_bytes(usage.stdout)
        if free < minimum_free:
            issues.append("disk_space_low")
        if capacity > maximum_capacity:
            issues.append("disk_capacity_exceeds_limit")
    except (subprocess.SubprocessError, ValueError, IndexError, OSError):
        issues.append("disk_metric_unavailable")
    return {
        "service": "koinon-chroma",
        "alerts": issues,
        "capacity_bytes": capacity,
        "free_bytes": free,
    }


def deliver(payload, url):
    endpoint = urlsplit(url)
    if endpoint.scheme != "https" and not (
        endpoint.scheme == "http" and endpoint.hostname == "127.0.0.1"
    ):
        raise ValueError("Alert destination requires TLS outside loopback")
    request = urllib.request.Request(
        url,
        method="POST",
        headers={"Content-Type": "application/json"},
        data=json.dumps(payload).encode(),
    )

    # Disable redirects to keep the receiver credential on its configured origin.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None

    with urllib.request.build_opener(NoRedirect).open(request, timeout=5) as response:
        if not 200 <= response.status < 300:
            raise RuntimeError("Alert receiver rejected the notification")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--webhook-file", type=Path, required=True)
    parser.add_argument("--minimum-free-bytes", required=True, type=int)
    parser.add_argument("--maximum-capacity-bytes", required=True, type=int)
    args = parser.parse_args()
    if not 0 < args.minimum_free_bytes < args.maximum_capacity_bytes:
        parser.error("Expected 0 < minimum free bytes < maximum capacity")
    result = observe(args.minimum_free_bytes, args.maximum_capacity_bytes)
    print(json.dumps(result), flush=True)
    if result["alerts"]:
        deliver(result, args.webhook_file.read_text().strip())
        raise SystemExit(1)
