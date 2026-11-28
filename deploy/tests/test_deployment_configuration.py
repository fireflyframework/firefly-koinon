# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Private local configuration boundaries; these tests do not start infrastructure."""

import base64
import importlib.util
import stat
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "local_configuration", DEPLOY / "generate_local_configuration.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_generated_configuration_separates_migration_authority_and_encryption_key(
    tmp_path,
):
    directory = module.generate(tmp_path / "private")
    runtime = dict(line.split("=", 1) for line in (directory / "runtime.env").read_text().splitlines())
    migration = dict(line.split("=", 1) for line in (directory / "migration.env").read_text().splitlines())
    assert "KOINON_MIGRATION_DATABASE_URL" not in runtime
    assert runtime["KOINON_CACHE_PROVIDER"] == "postgres"
    assert runtime["KOINON_CACHE_DATASOURCE"] == "primary"
    assert not any("REDIS" in key for key in runtime)
    assert not (directory / "redis_password").exists()
    assert "KOINON_MASTER_KEY" not in migration
    assert len(base64.urlsafe_b64decode(runtime["KOINON_MASTER_KEY"])) == 32
    assert (directory / "master_key").read_text().strip() == runtime["KOINON_MASTER_KEY"]
    assert (
        len(
            {
                value.split("@")[0]
                for key, value in runtime.items()
                if key.startswith("KOINON_") and key.endswith("DATABASE_URL")
            }
        )
        == 5
    )
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in directory.iterdir() if path.is_file())
    with pytest.raises(FileExistsError):
        module.generate(directory)
    assert (directory / "runtime.env").read_text().startswith("KOINON_OIDC_ISSUER=")


def test_compose_stages_only_service_credentials_and_preserves_existing_configuration(
    tmp_path,
):
    directory = module.generate(tmp_path / "private")
    expected = {
        "database_admin_password",
        "keycloak_database_password",
        "keycloak_admin_password",
        "demo_password",
        "oidc_client_secret",
    }
    staging = directory / "compose"
    originals = {name: (directory / name).read_bytes() for name in expected}
    assert {entry.name for entry in staging.iterdir()} == expected
    assert stat.S_IMODE(staging.stat().st_mode) == 0o700
    for name, original in originals.items():
        assert (staging / name).read_bytes() == original
        assert stat.S_IMODE((staging / name).stat().st_mode) == 0o444
    # Upgrade an existing installation, including a second run with active bind mounts.
    for file in staging.iterdir():
        file.unlink()
    staging.rmdir()
    module.stage_compose(directory)
    inode = (staging / "keycloak_database_password").stat().st_ino
    module.stage_compose(directory)
    assert (staging / "keycloak_database_password").stat().st_ino == inode
    assert {name: (directory / name).read_bytes() for name in expected} == originals


def test_compose_refuses_to_stage_insecure_or_empty_credentials(tmp_path):
    directory = module.generate(tmp_path / "private")
    directory.chmod(0o755)
    with pytest.raises(ValueError, match="private"):
        module.stage_compose(directory)
    directory.chmod(0o700)
    path = directory / "keycloak_database_password"
    path.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        module.stage_compose(directory)


def test_compose_keeps_mounted_files_unchanged_when_credentials_differ(tmp_path):
    directory = module.generate(tmp_path / "private")
    original = directory / "demo_password"
    mounted = directory / "compose" / original.name
    before = mounted.read_bytes()
    original.write_bytes(b"changed")
    with pytest.raises(ValueError, match="differs"):
        module.stage_compose(directory)
    assert mounted.read_bytes() == before


def test_fresh_structured_bootstrap_has_no_executable_default_password():
    migration = DEPLOY.parent / "packages/structured/migrations/versions/0007_rls.py"
    source = migration.read_text()
    assert "CREATE ROLE flyquery_admin NOLOGIN BYPASSRLS" in source
    assert "CREATE ROLE flyquery_app NOLOGIN NOSUPERUSER NOBYPASSRLS" in source
    assert "PASSWORD '" not in source


def test_first_local_startup_binds_the_listener_announced_to_mcp(tmp_path):
    directory = module.generate(tmp_path / "new-private")
    runtime = dict(line.split("=", 1) for line in (directory / "runtime.env").read_text().splitlines())
    assert runtime["PYFLY_SERVER_HOST"] == "127.0.0.1"
    assert runtime["PYFLY_SERVER_PORT"] == "18781"
    assert runtime["KOINON_MCP_ENABLED"] == "true"
    assert "KOINON_MCP_PUBLIC_URL" not in runtime
    service = (DEPLOY / "production/backend.service").read_text()
    assert "-m koinon.serve" in service
    assert "-m uvicorn" not in service


def test_first_startup_provisions_a_dedicated_oauth_key_with_an_empty_registration_registry(
    tmp_path,
):
    from cryptography.fernet import Fernet

    directory = module.generate(tmp_path / "oauth-private")
    runtime = dict(line.split("=", 1) for line in (directory / "runtime.env").read_text().splitlines())
    assert runtime["KOINON_MCP_OAUTH_ENABLED"] == "true"
    key = runtime["KOINON_MCP_OAUTH_ENCRYPTION_KEY"]
    assert key != runtime["KOINON_MASTER_KEY"]
    assert (directory / "mcp_oauth_key").read_text().strip() == key
    assert Fernet(key.encode()).decrypt(Fernet(key.encode()).encrypt(b"private")) == b"private"
    assert not any("CLIENTS" in name for name in runtime)
    assert "MCP_OAUTH" not in (directory / "migration.env").read_text()


def test_backup_preserves_explicit_tls_options_and_rejects_unknown_options():
    from sqlalchemy.engine import make_url

    spec = importlib.util.spec_from_file_location("backup_configuration", DEPLOY / "backup.py")
    backup = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backup)
    environment = backup.postgres_environment(
        make_url("postgresql://operator@db.example/knowledge?sslmode=verify-full&sslrootcert=/private/ca.pem")
    )
    assert environment["PGSSLMODE"] == "verify-full"
    assert environment["PGSSLROOTCERT"] == "/private/ca.pem"
    with pytest.raises(ValueError):
        backup.postgres_environment(make_url("postgresql://operator@db.example/knowledge?unknown=option"))


def test_fresh_environment_uses_isolated_proof_process_credentials(tmp_path):
    from sqlalchemy.engine import make_url

    directory = module.generate(tmp_path / "isolated-proof")

    def read(name):
        return dict(line.split("=", 1) for line in (directory / name).read_text().splitlines())

    api, worker, maintenance, migration = map(
        read, ("runtime.env", "worker.env", "maintenance.env", "migration.env")
    )
    assert api["KOINON_ANSWER_PROOFS_ENABLED"] == worker["KOINON_ANSWER_PROOFS_ENABLED"] == "true"
    assert api["KOINON_PROCESS_ROLE"] == "api"
    assert worker["KOINON_PROCESS_ROLE"] == "worker"
    api_url, worker_url, maintenance_url = map(
        make_url,
        (
            api["KOINON_DATABASE_URL"],
            worker["KOINON_DATABASE_URL"],
            maintenance["KOINON_ANSWER_MAINTENANCE_DATABASE_URL"],
        ),
    )
    assert len({api_url.username, worker_url.username, maintenance_url.username}) == 3
    assert len({api_url.password, worker_url.password, maintenance_url.password}) == 3
    assert worker["PYFLY_DATA_RELATIONAL_URL"] == worker["KOINON_DATABASE_URL"]
    assert migration["KOINON_ANSWER_PUBLISHER_DATABASE_URL"] == worker["KOINON_DATABASE_URL"]
    assert (
        migration["KOINON_ANSWER_MAINTENANCE_DATABASE_URL"]
        == maintenance["KOINON_ANSWER_MAINTENANCE_DATABASE_URL"]
    )
    assert worker_url.password not in (directory / "runtime.env").read_text()
    assert maintenance_url.password not in (directory / "runtime.env").read_text()
    assert maintenance_url.password not in (directory / "worker.env").read_text()
    assert "KOINON_MASTER_KEY" not in maintenance
    claimed = make_url(worker["KOINON_CLAIMED_DATABASE_URL"])
    assert claimed.username == "koinon_bulk_executor"
    assert claimed.password not in {api_url.password, worker_url.password, maintenance_url.password}
    assert migration["KOINON_CLAIMED_DATABASE_URL"] == worker["KOINON_CLAIMED_DATABASE_URL"]
    assert "KOINON_CLAIMED_DATABASE_URL" not in api
    assert "KOINON_CLAIMED_DATABASE_URL" not in maintenance
    unit = (DEPLOY / "production/conversation-worker.service").read_text()
    assert "EnvironmentFile=/etc/koinon/worker.env" in unit


def test_proof_role_configuration_requires_two_isolated_process_urls(monkeypatch):
    spec = importlib.util.spec_from_file_location("proof_roles", DEPLOY / "provision_roles.py")
    roles = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(roles)
    monkeypatch.delenv("KOINON_ANSWER_PUBLISHER_DATABASE_URL", raising=False)
    monkeypatch.delenv("KOINON_ANSWER_MAINTENANCE_DATABASE_URL", raising=False)
    assert roles.proof_process_urls(None, None) == ([], None, None)
    monkeypatch.setenv(
        "KOINON_ANSWER_PUBLISHER_DATABASE_URL",
        "postgresql://publisher:fixture@localhost/app",
    )
    with pytest.raises(ValueError, match="both"):
        roles.proof_process_urls(None, None)
    monkeypatch.setenv(
        "KOINON_ANSWER_MAINTENANCE_DATABASE_URL",
        "postgresql://maintenance:fixture@localhost/app",
    )
    urls, publisher, maintenance = roles.proof_process_urls(None, None)
    assert (publisher, maintenance) == ("publisher", "maintenance")
    assert urls[0][2] == roles.ROLES[0][2]
    assert urls[1][2] == ()
    with pytest.raises(ValueError, match="identity"):
        roles.proof_process_urls("another", None)
