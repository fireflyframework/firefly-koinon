# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise an isolated deployment of two locally loaded images."""

import json
import os
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from uuid import uuid4

from deployment import (
    DIRECTORY,
    check_volume_capacity,
    compose,
    docker,
    pack_config,
    tls_config,
)
from monitor import deliver, observe
from projection_qualification import exercise_projection
from provision import provision
from recovery import backup, restore

ROOT = DIRECTORY.parents[1]
TEST = ROOT / "packages/canon/tests/native/test_chroma_runtime.py"
NAME = "koinon_runtime_qualification"


def text(result):
    return result.stdout.decode().strip()


def measure():
    measurements = {}
    for role in ("chroma", "ingress"):
        identifier = text(compose("ps", "-q", role, capture_output=True))
        row = json.loads(docker("inspect", identifier, capture_output=True).stdout)[0]
        config = row["HostConfig"]
        if (
            not config["ReadonlyRootfs"]
            or "ALL" not in config["CapDrop"]
            or row["Config"]["User"] != "65534:65534"
        ):
            raise RuntimeError(f"Missing runtime restrictions on {role}")
        peak = int(
            text(
                compose(
                    "exec",
                    "-T",
                    role,
                    "cat",
                    "/sys/fs/cgroup/memory.peak",
                    capture_output=True,
                )
            )
        )
        if (
            not (0 < peak <= config["Memory"])
            or min(config["PidsLimit"], config["NanoCpus"]) <= 0
        ):
            raise RuntimeError(f"Missing or exceeded resource limits on {role}")
        measurements[role] = {
            "image": row["Image"],
            "memory_limit_bytes": config["Memory"],
            "peak_memory_bytes": peak,
            "pids_limit": config["PidsLimit"],
            "nanocpus": config["NanoCpus"],
        }
    return measurements


def exercise(platform, server, ingress, output, python, *, product_projection=False):
    dimension = 64 if product_projection else 2
    project = "chroma-qualification-" + uuid4().hex
    volumes = {
        role: f"{project}-{role}" for role in ("data", "restore", "config", "tls")
    }
    # Separate Docker VMs can assign the same guest port on their common host.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        loopback_port = probe.getsockname()[1]
    environment = {
        "COMPOSE_PROJECT_NAME": project,
        "CHROMA_PLATFORM": platform,
        "CHROMA_PORT": str(loopback_port),
        "CHROMA_IMAGE": server,
        "CHROMA_INGRESS_IMAGE": ingress,
        "CHROMA_DATA_VOLUME": volumes["data"],
        "CHROMA_CONFIG_VOLUME": volumes["config"],
        "CHROMA_TLS_VOLUME": volumes["tls"],
    }
    os.environ.update(environment)
    operations = {}
    created = []
    with tempfile.TemporaryDirectory(
        prefix="chroma-private-", dir=output.parent
    ) as private:
        private = Path(private)
        cert, key = private / "server.crt", private / "server.key"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-keyout",
                str(key),
                "-out",
                str(cert),
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=DNS:localhost,IP:127.0.0.1",
            ],
            check=True,
            capture_output=True,
        )
        token = secrets.token_hex(32)
        (private / "token").write_text(token)
        test_env = {
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "KOINON_CHROMA_RUNTIME_CONFIG": str(private / "runtime.json"),
            "PYTHONPATH": os.pathsep.join(
                str(ROOT / "packages" / name / "src")
                for name in ("canon", "shared", "storage", "structured")
            ),
        }

        def tests(stage, selector, *, release_stage=True, **extra):
            junit = f"{stage}.junit.xml"
            subprocess.run(
                [
                    python,
                    "-m",
                    "pytest",
                    "-p",
                    "no:cacheprovider",
                    "--confcutdir=" + str(TEST.parent),
                    "-o",
                    "addopts=",
                    "-o",
                    "asyncio_mode=auto",
                    "-q",
                    str(TEST),
                    "-k",
                    selector,
                    "-o",
                    "junit_family=xunit1",
                    "--junitxml",
                    str(output / junit),
                ],
                check=True,
                cwd=ROOT,
                env={**test_env, **extra},
            )
            if release_stage:
                operations[stage] = {"exit_code": 0, "junit": junit}

        def healthy():
            compose("up", "-d", "--wait", "--wait-timeout", "90")
            # Docker host forwarding may lag container health on a VM.
            deadline = time.monotonic() + 30
            result = None
            while time.monotonic() < deadline:
                result = subprocess.run(
                    [
                        "curl",
                        "--disable",
                        "--silent",
                        "--noproxy",
                        "*",
                        "--max-time",
                        "2",
                        "--cacert",
                        str(cert),
                        "--output",
                        os.devnull,
                        "--write-out",
                        "%{http_code}",
                        endpoint + "/",
                    ],
                    capture_output=True,
                    check=False,
                )
                if result.stdout == b"401" and result.returncode == 0:
                    return
                time.sleep(0.3)
            raise RuntimeError(
                f"TLS listener unavailable on {endpoint}: {result.returncode}"
            )

        try:
            backing = os.environ.get("KOINON_CHROMA_REFERENCE_VOLUMES")
            minimum_free, maximum_capacity = (
                (64 * 1024**2, 1024**3) if backing else (1, 2**63 - 1)
            )
            devices = set()
            for role, volume in volumes.items():
                options = []
                if backing and role in {"data", "restore"}:
                    mount = Path(backing) / role
                    if not mount.is_mount() or mount.stat().st_dev in devices:
                        raise RuntimeError(
                            "Reference volumes need separate mounted filesystems"
                        )
                    devices.add(mount.stat().st_dev)
                    directory = mount / ("projection" if product_projection else "content")
                    options = [
                        "--opt",
                        "type=none",
                        "--opt",
                        "o=bind",
                        "--opt",
                        f"device={directory}",
                    ]

                docker(
                    "volume",
                    "create",
                    "--label",
                    f"koinon.qualification={project}",
                    *options,
                    volume,
                    capture_output=True,
                )
                created.append(volume)
            check_volume_capacity(
                ingress, volumes["restore"], minimum_free, maximum_capacity
            )
            capacity, _ = check_volume_capacity(
                ingress, volumes["data"], minimum_free, maximum_capacity
            )
            try:
                check_volume_capacity(ingress, volumes["data"], 1, capacity - 1)
            except ValueError as exc:
                if "violates disk limits" not in str(exc):
                    raise
            else:
                raise RuntimeError("Over-capacity volume was admitted")
            pack_config(
                ingress,
                volumes["config"],
                {"chroma.yaml": b"persist_path: /data\nport: 8000\n"},
            )
            compose("up", "-d", "--wait", "--wait-timeout", "90", "chroma")
            collection = provision(
                ingress, platform, project + "_backend", NAME, dimension
            )
            identity = collection["id"]
            row = json.dumps(collection).encode()
            profile = (
                subprocess.check_output(
                    [
                        python,
                        "-c",
                        "import json, sys; from flycanon.core.services.retrieval.chroma_store import chroma_profile_sha256; r=json.load(sys.stdin); print(chroma_profile_sha256(r['configuration_json'],r['schema']))",
                    ],
                    input=row,
                    env=test_env,
                )
                .decode()
                .strip()
            )
            files = tls_config(NAME, identity, token)
            files.update(
                {
                    "server.crt": cert.read_bytes(),
                    "ca.crt": cert.read_bytes(),
                    "server.key": key.read_bytes(),
                }
            )
            pack_config(ingress, volumes["tls"], files)
            compose("up", "-d", "--wait", "--wait-timeout", "90", "ingress")
            port = text(compose("port", "ingress", "8443", capture_output=True)).rsplit(
                ":", 1
            )[1]
            endpoint = "https://127.0.0.1:" + port
            descriptor = {
                "fixture": "koinon-disposable-chroma-1.5.9",
                "endpoint": endpoint,
                "ca_file": str(cert),
                "token_file": str(private / "token"),
                "collection_name": NAME,
                "collection_id": identity,
                "profile_sha256": profile,
                "dimension": dimension,
                "tenant": "default_tenant",
                "database": "default_database",
            }
            (private / "runtime.json").write_text(json.dumps(descriptor))
            healthy()
            if product_projection:
                return exercise_projection(
                    ROOT, python, output, test_env, server, ingress
                )
            tests("adapter", "not restart and not unavailable")
            tests("seed", "restart", KOINON_CHROMA_RESTART_STAGE="seed")
            measured = subprocess.check_output(
                [
                    python,
                    str(DIRECTORY / "workload.py"),
                    "--config",
                    str(private / "runtime.json"),
                    "--records",
                    "64",
                    "--queries",
                    "32",
                    "--batch",
                    "16",
                ],
                env=test_env,
            )
            workload = json.loads(measured)
            resources = measure()
            try:
                backup(server, volumes["data"], private / "active.tar")
            except RuntimeError as exc:
                if "Stop every writer" not in str(exc):
                    raise
            else:
                raise RuntimeError("Live backup was admitted")
            compose("stop", "chroma")
            archive = private / "backup.tar"
            digest = backup(server, volumes["data"], archive)
            tests("unavailable", "unavailable", KOINON_CHROMA_EXPECT_UNAVAILABLE="1")
            unavailable = observe(1, 2**63 - 1)
            healthy()
            tests("graceful_restart", "restart", KOINON_CHROMA_RESTART_STAGE="verify")
            compose("kill", "-s", "SIGKILL", "chroma")
            healthy()
            tests("forced_recovery", "restart", KOINON_CHROMA_RESTART_STAGE="verify")
            compose("rm", "--stop", "--force", "chroma")
            try:
                restore(server, volumes["restore"], archive, "0" * 64)
            except ValueError as exc:
                if "SHA-256 mismatch" not in str(exc):
                    raise
            else:
                raise RuntimeError("Restore admitted the wrong backup digest")
            restore(server, volumes["restore"], archive, digest)
            try:
                restore(server, volumes["restore"], archive, digest)
            except subprocess.CalledProcessError as exc:
                if exc.returncode != 3:
                    raise
            else:
                raise RuntimeError("Restore overwrote an occupied volume")
            os.environ["CHROMA_DATA_VOLUME"] = volumes["restore"]
            healthy()
            tests("restore", "restart", KOINON_CHROMA_RESTART_STAGE="verify")
            restored = observe(minimum_free, maximum_capacity)
            low_disk = observe(2**63 - 2, 2**63 - 1)
            if (
                restored["alerts"]
                or "collection_unavailable" not in unavailable["alerts"]
                or "disk_space_low" not in low_disk["alerts"]
            ):
                raise RuntimeError(
                    "Monitoring failed to distinguish outage, recovery and disk pressure"
                )
            deliveries = []
            receipts = []

            class Receiver(BaseHTTPRequestHandler):
                def do_POST(self):
                    deliveries.append(
                        json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    )
                    receipts.append(
                        {"delivery_id": uuid4().hex, "payload": deliveries[-1]}
                    )
                    self.send_response(204)
                    self.end_headers()

                def log_message(self, *_):
                    pass

            with HTTPServer(("127.0.0.1", 0), Receiver) as receiver:
                thread = threading.Thread(target=receiver.serve_forever)
                thread.start()
                try:
                    for event in (unavailable, low_disk):
                        deliver(event, f"http://127.0.0.1:{receiver.server_port}")
                finally:
                    receiver.shutdown()
                    thread.join()
            if deliveries != [unavailable, low_disk]:
                raise RuntimeError(
                    "Alert receiver did not receive the two expected observations"
                )
            compose("rm", "--stop", "--force", "chroma")
            os.environ["CHROMA_DATA_VOLUME"] = volumes["data"]
            healthy()
            tests(
                "rollback",
                "restart",
                release_stage=False,
                KOINON_CHROMA_RESTART_STAGE="verify",
            )
            (output / "capacity.json").write_text(
                json.dumps(
                    {
                        "resources_after_seed": resources,
                        "workload": workload,
                        "rollback": {
                            "restored_original_volume": True,
                            "junit": "rollback.junit.xml",
                        },
                        "rejected_operations": [
                            "oversized_volume",
                            "live_backup",
                            "wrong_backup_digest",
                            "occupied_restore_volume",
                        ],
                        "storage": restored,
                        "delivered_to": "local-test-receiver",
                        "low_disk_exercise": "threshold raised above available bytes",
                        "alerts_received": deliveries,
                        "receiver_receipts": receipts,
                        "data_volume": volumes["data"],
                        "restored_volume": volumes["restore"],
                        "storage_limits": {
                            "minimum_free_bytes": minimum_free,
                            "disk_limit_bytes": maximum_capacity,
                        },
                        "separate_filesystems": len(devices) == 2,
                        "backup_sha256": digest,
                        "bytes_backed_up": archive.stat().st_size,
                    },
                    indent=2,
                )
            )
        finally:
            compose("down", "--timeout", "5")
            for volume in reversed(created):
                docker("volume", "rm", volume, capture_output=True)
    return operations
