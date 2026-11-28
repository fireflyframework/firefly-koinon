# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Create a collection-scoped TLS configuration for the Chroma Compose deployment."""

from __future__ import annotations

import argparse
import io
import os
import re
import subprocess
import tarfile
from pathlib import Path
from uuid import UUID

DIRECTORY = Path(__file__).resolve().parent
COLLECTIONS = "/api/v2/tenants/default_tenant/databases/default_database/collections"


def docker(*args, **kwargs):
    context = os.environ.get("DOCKER_CONTEXT")
    cli = ["docker", "--context", context] if context else ["docker"]
    return subprocess.run([*cli, *map(str, args)], check=True, **kwargs)


def compose(*args, **kwargs):
    return docker("compose", "-f", DIRECTORY / "compose.yaml", *args, **kwargs)


def disk_bytes(output):
    fields = output.decode().splitlines()[-1].split()
    return int(fields[-5]) * 1024, int(fields[-3]) * 1024


def check_volume_capacity(image, volume, minimum_free, maximum_capacity):
    if not 0 < minimum_free < maximum_capacity:
        raise ValueError("Invalid configured disk thresholds")
    # Check the actual filesystem on the selected daemon before admitting writes.
    docker("volume", "inspect", volume, stdout=subprocess.DEVNULL)
    usage = docker(
        "run",
        "--rm",
        "--platform",
        os.environ["CHROMA_PLATFORM"],
        "--pull=never",
        "--network=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--read-only",
        "--mount",
        f"type=volume,source={volume},target=/data,readonly,volume-nocopy",
        "--entrypoint=df",
        image,
        "-Pk",
        "/data",
        capture_output=True,
    )
    capacity, free = disk_bytes(usage.stdout)
    if capacity > maximum_capacity or free < minimum_free:
        raise ValueError(
            f"Data volume violates disk limits: capacity={capacity}, free={free}"
        )
    return capacity, free


def admit_storage(image):
    return check_volume_capacity(
        image,
        os.environ["CHROMA_DATA_VOLUME"],
        int(os.environ["CHROMA_MIN_FREE"]),
        int(os.environ["CHROMA_DISK_LIMIT"]),
    )


def pack_config(image, volume, files):
    # Use the daemon's volume even when the Docker context points at a remote VM.
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as writer:
        for name, data in files.items():
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(data), 0o444
            writer.addfile(member, io.BytesIO(data))
    docker(
        "run",
        "--rm",
        "-i",
        "--pull=never",
        "--platform",
        os.environ["CHROMA_PLATFORM"],
        "--user=0:0",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "-v",
        f"{volume}:/config",
        "--entrypoint=tar",
        image,
        "-xmf",
        "-",
        "-C",
        "/config",
        input=payload.getvalue(),
    )


def validate_collection(collection):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{1,61}[a-zA-Z0-9]", collection):
        raise ValueError("Unsupported collection name")


def tls_config(collection, identity, token):
    validate_collection(collection)
    ident = str(UUID(identity))
    if not re.fullmatch(r"[0-9a-f]{64}", token):
        raise ValueError("Expected a 256-bit lowercase hex token")
    paths = [("GET", f"{COLLECTIONS}/{collection}")] + [
        ("POST", f"{COLLECTIONS}/{ident}/{operation}")
        for operation in ("add", "get", "upsert", "query", "delete")
    ]
    rules = "\n".join(f"        ~^{method}:{path}$ 1;" for method, path in paths)
    nginx = f"""worker_processes 1;
pid /tmp/nginx.pid;
error_log /dev/stderr warn;
events {{ worker_connections 128; }}
http {{
    client_body_temp_path /tmp/body;
    proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fastcgi;
    uwsgi_temp_path /tmp/uwsgi;
    scgi_temp_path /tmp/scgi;
    log_format bounded '$request_method $status $request_time';
    access_log /dev/stdout bounded;
    map $http_authorization $authorized {{ default 0; "~^Bearer {token}$" 1; }}
    map "$request_method:$request_uri" $allowed {{ default 0;
{rules}
    }}
    server {{
        listen 8443 ssl;
        ssl_certificate /tls/server.crt;
        ssl_certificate_key /tls/server.key;
        ssl_protocols TLSv1.2 TLSv1.3;
        client_max_body_size 4m;
        if ($authorized = 0) {{ return 401; }}
        if ($allowed = 0) {{ return 403; }}
        location / {{
            resolver 127.0.0.11 valid=2s ipv6=off;
            set $backend chroma:8000;
            proxy_pass http://$backend;
            proxy_set_header Authorization "";
            proxy_connect_timeout 2s;
            proxy_read_timeout 10s;
            proxy_send_timeout 10s;
        }}
    }}
}}
"""
    curl = f'header = "Authorization: Bearer {token}"\nurl = "https://localhost:8443{COLLECTIONS}/{collection}"\n'
    # Readiness requires the exact preprovisioned collection through the TLS boundary.
    ready = f'''set -eu
body=$(curl --disable --fail --silent --show-error --noproxy '*' --max-time 3 \\
    --cacert /tls/ca.crt --config /tls/ready.curl)
printf '%s' "$body" | grep -Eq '"id"[[:space:]]*:[[:space:]]*"{ident}"'
'''
    return {
        "nginx.conf": nginx.encode(),
        "ready.sh": ready.encode(),
        "ready.curl": curl.encode(),
    }


def install_profile(args):
    admit_storage(args.image)
    files = tls_config(args.collection, args.identity, args.token.read_text().strip())
    files.update(
        {
            "server.crt": args.certificate.read_bytes(),
            "server.key": args.key.read_bytes(),
            "ca.crt": args.ca.read_bytes(),
        }
    )
    pack_config(
        args.image,
        args.config_volume,
        {"chroma.yaml": b"persist_path: /data\nport: 8000\n"},
    )
    pack_config(args.image, args.tls_volume, files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("image", "config-volume", "tls-volume", "collection", "identity"):
        parser.add_argument("--" + option, required=True)
    for option in ("token", "certificate", "key", "ca"):
        parser.add_argument("--" + option, type=Path, required=True)
    install_profile(parser.parse_args())
