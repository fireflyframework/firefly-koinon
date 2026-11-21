# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Source startup independently enforces its isolated primary database identity."""

import pytest
from pyfly.container.exceptions import BeanCreationException
from test_source_migration_postgres import source_database as source_database


@pytest.fixture
def provisioned_source_processes(source_database, tmp_path, monkeypatch):
    """Exercise the deployment provisioner with freshly generated isolated credentials."""
    from test_source_migration_postgres import process_role_urls

    target, _, _ = source_database
    with process_role_urls(target, tmp_path, monkeypatch) as urls:
        yield target, urls


@pytest.mark.integration
@pytest.mark.parametrize(
    "role,overgrant",
    [
        ("api", None),
        ("worker", None),
        ("worker", "table"),
        ("worker", "column"),
        ("worker", "helper"),
        ("api", "mutator"),
    ],
)
async def test_actual_startup_accepts_only_exact_source_privileges(
    provisioned_source_processes, role, overgrant
):
    import psycopg
    from psycopg import sql
    from pyfly.context import ApplicationContext
    from pyfly.core import Config

    from koinon.integrations.content_sources.process_readiness import (
        SourceProcessReadiness,
        register_source_process,
    )
    from koinon.integrations.content_sources.read_repository import SourceReadRepository
    from koinon.integrations.content_sources.structure_publication_guards import (
        ALL_SIGNATURES,
        ENTRYPOINTS,
        READ_ENTRYPOINTS,
        TABLE,
    )

    target, urls = provisioned_source_processes
    url = urls["KOINON_DATABASE_URL" if role == "api" else "KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
    username = url.username
    functions = []
    with psycopg.connect(target.render_as_string(hide_password=False), autocommit=True) as administrator:
        if overgrant == "helper":
            functions.append(
                next(value for value in ALL_SIGNATURES if value not in (*ENTRYPOINTS, *READ_ENTRYPOINTS))
            )
        if overgrant == "mutator":
            functions.append(ENTRYPOINTS[0])
        for signature in functions:
            administrator.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION public." + signature + " TO {}").format(
                    sql.Identifier(username),
                )
            )
        if overgrant in {"table", "column"}:
            privilege = "UPDATE" if overgrant == "table" else "UPDATE (id)"
            administrator.execute(
                sql.SQL("GRANT " + privilege + " ON public.{} TO {}").format(
                    sql.Identifier(TABLE),
                    sql.Identifier(username),
                )
            )
    connection_url = url.set(drivername="postgresql+asyncpg").render_as_string(hide_password=False)
    context = ApplicationContext(
        Config(
            {
                "koinon": {
                    "process": {"role": role},
                    "content_sources": {"enabled": True, "synchronization_enabled": True},
                    "answers": {
                        "release_proofs": {
                            "enabled": False,
                            "api_role": urls["KOINON_DATABASE_URL"].username,
                            "publisher_role": urls["KOINON_ANSWER_PUBLISHER_DATABASE_URL"].username,
                        }
                    },
                },
                "pyfly": {
                    "banner": {"mode": "off"},
                    "eda": {"provider": "memory"},
                    "data": {"relational": {"enabled": True, "ddl-auto": "none", "url": connection_url}},
                },
            }
        )
    )
    context.register_bean(SourceReadRepository)
    register_source_process(context)
    try:
        if overgrant is None:
            await context.start()
            assert context.get_bean(SourceProcessReadiness).process.username == username
        else:
            with pytest.raises(BeanCreationException, match="Source process") as failure:
                await context.start()
            assert isinstance(failure.value.__cause__, ValueError)
    finally:
        await context.stop()


# Source-runtime composition must enforce its database identity independently of
# the separate answer-proof rollout.
@pytest.mark.parametrize("role", ["api", "worker"])
def test_synchronization_rejects_shared_primary_identity_when_answer_proofs_disabled(role):
    from pyfly.context import ApplicationContext
    from pyfly.core import Config

    from koinon.integrations.content_sources.configuration import register_source_synchronization
    from koinon.integrations.content_sources.settings import ContentSourceSettings

    context = ApplicationContext(
        Config(
            {
                "koinon": {
                    "process": {"role": role},
                    "answers": {
                        "release_proofs": {
                            "enabled": False,
                            "api_role": "catalog_api",
                            "publisher_role": "source_worker",
                        }
                    },
                },
                "pyfly": {"data": {"relational": {"url": "postgresql+asyncpg://shared@localhost/test"}}},
            }
        )
    )
    context.container.register_instance(
        ContentSourceSettings,
        ContentSourceSettings(enabled=True, synchronization_enabled=True),
    )
    with pytest.raises(ValueError, match="Source.*identity"):
        register_source_synchronization(context, controllers=role == "api")


@pytest.fixture
def other_cluster(provisioned_source_processes, tmp_path):
    """Independent PostgreSQL instance with the same database name and restricted writer."""
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path

    import psycopg
    from psycopg import sql

    config = shutil.which("pg_config")
    if not config:
        pytest.skip("Requires local PostgreSQL server binaries for a second cluster")
    binaries = Path(subprocess.check_output([config, "--bindir"], text=True).strip())
    if not (binaries / "initdb").is_file():
        pytest.skip("Requires initdb for a second PostgreSQL cluster")
    target, roles = provisioned_source_processes
    native = roles["KOINON_CANON_DATABASE_URL"]
    data = tmp_path / "other-cluster"
    subprocess.run(
        [binaries / "initdb", "-D", data, "-U", "postgres", "-A", "trust", "--no-locale", "--encoding=UTF8"],
        check=True,
        capture_output=True,
        timeout=30,
    )
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="koinon-pg-") as socket:
        command = [binaries / "pg_ctl", "-D", data, "-w"]
        subprocess.run(
            [
                *command,
                "-l",
                tmp_path / "other.log",
                "-o",
                f"-c listen_addresses='' -c unix_socket_directories={socket}",
                "start",
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        try:
            with psycopg.connect(dbname="postgres", host=socket, user="postgres", autocommit=True) as session:
                session.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target.database)))
                session.execute(
                    sql.SQL("CREATE ROLE {} LOGIN NOINHERIT").format(sql.Identifier(native.username))
                )
            with psycopg.connect(dbname=target.database, host=socket, user=native.username) as writer:
                assert writer.execute("SELECT current_database(),current_user").fetchone() == (
                    target.database,
                    native.username,
                )
            yield native.set(drivername="postgresql+asyncpg", host="", port=5432, query={"host": socket})
        finally:
            subprocess.run([*command, "stop"], check=True, capture_output=True, timeout=30)


@pytest.mark.integration
@pytest.mark.parametrize(
    "role,foreign",
    [("api", False), ("worker", False), ("claimed", False), ("supervisor", False), ("api", True)],
)
async def test_folder_startup_rejects_split_database_before_serving_or_claiming(
    provisioned_source_processes, role, foreign, request
):
    from flycanon.config import CanonSettings
    from pyfly.context import ApplicationContext
    from pyfly.core import Config

    from koinon.integrations.content_sources.process_readiness import register_source_process
    from koinon.integrations.content_sources.read_repository import SourceReadRepository

    _, urls = provisioned_source_processes
    api = urls["KOINON_DATABASE_URL"]
    publisher = urls["KOINON_ANSWER_PUBLISHER_DATABASE_URL"]
    executor = urls["KOINON_CLAIMED_DATABASE_URL"]
    primary = {"api": api, "worker": publisher, "claimed": executor, "supervisor": publisher}[role]
    native = urls["KOINON_CANON_DATABASE_URL"].set(drivername="postgresql+asyncpg")

    for shared in (True, False):
        location = native.set(host="localhost", database=native.database if shared else "postgres")
        if not shared and foreign:
            location = request.getfixturevalue("other_cluster")
        context = ApplicationContext(
            Config(
                {
                    "koinon": {
                        "process": {"role": role},
                        "answers": {
                            "release_proofs": {
                                "api_role": api.username,
                                "publisher_role": publisher.username,
                                "executor_role": executor.username,
                            }
                        },
                    },
                    "pyfly": {
                        "banner": {"mode": "off"},
                        "eda": {"provider": "memory"},
                        "data": {
                            "relational": {
                                "enabled": True,
                                "ddl-auto": "none",
                                "url": primary.set(drivername="postgresql+asyncpg").render_as_string(
                                    hide_password=False
                                ),
                                "datasources": {
                                    "documents": {"url": location.render_as_string(hide_password=False)}
                                },
                            }
                        },
                    },
                }
            )
        )
        context.container.register_instance(
            CanonSettings, CanonSettings(datasource_name="documents"), name="canon.settings"
        )
        context.register_bean(SourceReadRepository)
        register_source_process(context)
        try:
            if shared:
                await context.start()
            else:
                with pytest.raises(BeanCreationException, match="same PostgreSQL database") as rejected:
                    await context.start()
                assert native.password not in str(rejected.value)
        finally:
            await context.stop()
