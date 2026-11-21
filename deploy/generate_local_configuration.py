# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Generate local-only credentials into a new private directory without printing them."""

import argparse
import base64
import errno
import os
import secrets
import stat
import tempfile
from pathlib import Path

COMPOSE_CREDENTIALS = (
    "database_admin_password",
    "keycloak_database_password",
    "keycloak_admin_password",
    "demo_password",
    "oidc_client_secret",
)


def _require_private_directory(path: Path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError(f"Expected an owner-only private directory: {path}")


def stage_compose(directory: Path):
    """Prepare read-only bind sources for containers running under separate UIDs."""
    _require_private_directory(directory)
    credentials = {}
    for name in COMPOSE_CREDENTIALS:
        source = directory / name
        info = source.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError(f"Expected a private credential file: {source}")
        value = source.read_bytes()
        if not value.rstrip(b"\n"):
            raise ValueError(f"Credential is empty: {source}")
        credentials[name] = value

    stage = directory / "compose"
    if not stage.exists():
        with tempfile.TemporaryDirectory(dir=directory) as temp:
            prepared = Path(temp)
            for name, value in credentials.items():
                target = prepared / name
                target.write_bytes(value)
                target.chmod(0o444)
            try:
                prepared.rename(stage)
            except OSError as exc:
                if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                    raise
    _require_private_directory(stage)
    if {entry.name for entry in stage.iterdir()} != set(COMPOSE_CREDENTIALS):
        raise ValueError(f"Unexpected entries in staged credential directory: {stage}")
    for name, value in credentials.items():
        target = stage / name
        info = target.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o444
            or target.read_bytes() != value
        ):
            raise ValueError(f"Staged credential differs from its protected source: {name}")
    return stage


def generate(directory: Path):
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    values = {name: secrets.token_urlsafe(36) for name in COMPOSE_CREDENTIALS}

    def write(name, value):
        descriptor = os.open(directory / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as target:
            target.write(value + "\n")

    for name, value in values.items():
        write(name, value)
    master_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    write("master_key", master_key)
    mcp_oauth_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    write("mcp_oauth_key", mcp_oauth_key)
    runtime = {
        "KOINON_OIDC_ISSUER": "http://127.0.0.1:18784/realms/koinon",
        "KOINON_OIDC_CLIENT_ID": "koinon-browser",
        "KOINON_OIDC_API_AUDIENCE": "koinon-api",
        "KOINON_OIDC_CLIENT_SECRET": values["oidc_client_secret"],
        "KOINON_FRONTEND_URI": "http://127.0.0.1:18782",
        "KOINON_SCHEMA_POLICY": "validate",
        "KOINON_CACHE_ENABLED": "true",
        "KOINON_CACHE_PROVIDER": "postgres",
        "KOINON_CACHE_DATASOURCE": "primary",
        "KOINON_MASTER_KEY": master_key,
        "KOINON_ASSISTANTS_ALLOWED_PROVIDER_HOSTS": '["127.0.0.1","localhost"]',
        "PYFLY_SERVER_HOST": "127.0.0.1",
        "PYFLY_SERVER_PORT": "18781",
        "KOINON_MCP_ENABLED": "true",
        "KOINON_MCP_OAUTH_ENABLED": "true",
        "KOINON_MCP_OAUTH_ENCRYPTION_KEY": mcp_oauth_key,
        "KOINON_PROCESS_ROLE": "api",
        "KOINON_ANSWER_PROOFS_ENABLED": "true",
        "KOINON_ANSWER_PROOFS_API_ROLE": "koinon_catalog",
        "KOINON_ANSWER_PROOFS_PUBLISHER_ROLE": "koinon_answer_publisher",
    }
    for key, role in (
        ("KOINON_DATABASE_URL", "koinon_catalog"),
        ("KOINON_CANON_DATABASE_URL", "koinon_canon"),
        ("KOINON_CANON_ADMIN_DATABASE_URL", "koinon_canon_admin"),
        ("KOINON_STRUCTURED_DATABASE_URL", "koinon_structured"),
        ("KOINON_STRUCTURED_ADMIN_DATABASE_URL", "koinon_structured_admin"),
    ):
        runtime[key] = f"postgresql+asyncpg://{role}:{secrets.token_urlsafe(36)}@127.0.0.1:18783/koinon"
    runtime["PYFLY_DATA_RELATIONAL_URL"] = runtime["KOINON_DATABASE_URL"]
    runtime["FLYCANON_DATABASE_URL"] = runtime["KOINON_CANON_DATABASE_URL"]
    runtime["FLYCANON_ADMIN_DATABASE_URL"] = runtime["KOINON_CANON_ADMIN_DATABASE_URL"]
    runtime["FLYQUERY_DATABASE_URL"] = runtime["KOINON_STRUCTURED_DATABASE_URL"]
    runtime["FLYQUERY_DATABASE_URL_ADMIN"] = runtime["KOINON_STRUCTURED_ADMIN_DATABASE_URL"]
    migration = {
        key: value
        for key, value in runtime.items()
        if key.startswith("KOINON_") and key.endswith("_DATABASE_URL")
    }
    migration["KOINON_DATABASE_URL"] = runtime["KOINON_DATABASE_URL"]
    migration["KOINON_MIGRATION_DATABASE_URL"] = (
        f"postgresql+asyncpg://koinon_migrator:{values['database_admin_password']}@127.0.0.1:18783/koinon"
    )
    worker = {**runtime, "KOINON_PROCESS_ROLE": "worker"}
    worker["KOINON_DATABASE_URL"] = (
        f"postgresql+asyncpg://koinon_answer_publisher:{secrets.token_urlsafe(36)}@127.0.0.1:18783/koinon"
    )
    worker["PYFLY_DATA_RELATIONAL_URL"] = worker["KOINON_DATABASE_URL"]
    worker["KOINON_CLAIMED_DATABASE_URL"] = (
        f"postgresql+asyncpg://koinon_bulk_executor:{secrets.token_urlsafe(36)}@127.0.0.1:18783/koinon"
    )
    maintenance = {
        "KOINON_ANSWER_MAINTENANCE_DATABASE_URL": (
            f"postgresql+asyncpg://koinon_answer_maintenance:{secrets.token_urlsafe(36)}@127.0.0.1:18783/koinon"
        )
    }
    migration["KOINON_ANSWER_PUBLISHER_DATABASE_URL"] = worker["KOINON_DATABASE_URL"]
    migration["KOINON_CLAIMED_DATABASE_URL"] = worker["KOINON_CLAIMED_DATABASE_URL"]
    migration.update(maintenance)
    write("worker.env", "\n".join(f"{key}={value}" for key, value in worker.items()))
    write(
        "maintenance.env",
        "\n".join(f"{key}={value}" for key, value in maintenance.items()),
    )
    write("runtime.env", "\n".join(f"{key}={value}" for key, value in runtime.items()))
    write("migration.env", "\n".join(f"{key}={value}" for key, value in migration.items()))
    stage_compose(directory)
    return directory


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--stage-compose",
        action="store_true",
        help="Stage an existing installation's Docker credentials",
    )
    args = parser.parse_args()
    if args.stage_compose:
        print("Compose credentials staged at", stage_compose(args.directory))
    else:
        print("Private local configuration generated at", generate(args.directory))
