# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Cold backup and restore of an exclusively owned Chroma data volume."""

import argparse
import hashlib
import json
import os
import subprocess
import tarfile
from pathlib import Path, PurePosixPath

from deployment import docker


def volume_idle(volume):
    docker("volume", "inspect", volume, stdout=subprocess.DEVNULL)
    mounted = docker(
        "ps", "--filter", f"volume={volume}", "-q", capture_output=True
    ).stdout.strip()
    if mounted:
        raise RuntimeError(f"Stop every writer before using volume {volume}")


def archive_command(image, volume, *, writing=False):
    return [
        "run",
        "--rm",
        "-i",
        "--pull=never",
        "--platform",
        os.environ["CHROMA_PLATFORM"],
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user=65534:65534",
        "-v",
        f"{volume}:/data:{'rw' if writing else 'ro'}",
        "--entrypoint=sh",
        image,
        "-ec",
    ]


def backup(image, volume, path):
    volume_idle(volume)
    file = path.open("xb")
    try:
        with file:
            os.fchmod(file.fileno(), 0o600)
            docker(
                *archive_command(image, volume),
                "cd /data; test -s chroma.sqlite3; exec tar -cf - .",
                stdout=file,
            )
    except BaseException:
        path.unlink()
        raise
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def restore(image, volume, path, digest):
    volume_idle(volume)
    with path.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != digest:
            raise ValueError("Backup SHA-256 mismatch")
        source.seek(0)
        with tarfile.open(fileobj=source, mode="r:") as archive:
            seen = set()
            for entry in archive:
                name = PurePosixPath(entry.name)
                if (
                    name.is_absolute()
                    or ".." in name.parts
                    or name in seen
                    or not (entry.isdir() or entry.isfile())
                ):
                    raise ValueError("Invalid entry in Chroma backup")
                seen.add(name)
            if PurePosixPath("chroma.sqlite3") not in seen:
                raise ValueError("Missing Chroma database")
        source.seek(0)
        docker(
            *archive_command(image, volume, writing=True),
            'cd /data; if test -n "$(ls -A)"; then echo "Restore destination is not empty" >&2; exit 3; fi; exec tar --no-same-owner -xf -',
            stdin=source,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["backup", "restore"])
    parser.add_argument("--image", required=True)
    parser.add_argument("--volume", required=True)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--sha256")
    args = parser.parse_args()
    if args.operation == "backup":
        print(json.dumps({"sha256": backup(args.image, args.volume, args.archive)}))
    elif args.sha256:
        restore(args.image, args.volume, args.archive, args.sha256)
    else:
        parser.error("Restore requires the trusted backup SHA-256")
