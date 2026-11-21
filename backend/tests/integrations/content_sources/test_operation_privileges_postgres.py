# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise durable folder operation privileges through the production startup checks."""

import secrets
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from pyfly.kernel import ConflictException
from sqlalchemy.ext.asyncio import create_async_engine
from test_source_migration_postgres import load, process_role_urls, upgrade_sources
from test_source_migration_postgres import source_database as source_database

from koinon.integrations.content_sources.adoption_postgres import FolderVerifierRecords
from koinon.integrations.content_sources.paused_verification_records import PausedVerificationRecords
from koinon.integrations.content_sources.process_readiness import SourceProcessIdentity, verify_source_process
from koinon.integrations.content_sources.provider_observation import ObservationUnavailable
from koinon.integrations.content_sources.provider_observation_host import ProviderObservationRecords


@pytest.fixture
def provisioned_source_processes(source_database, tmp_path, monkeypatch):
    owner, _, _ = source_database
    extra = {}
    for prefix in (
        "KOINON_FOLDER_VERIFIER_DATABASE",
        "KOINON_FOLDER_VERIFIER_CANON_DATABASE",
        "KOINON_PROVIDER_OBSERVATION_DATABASE",
    ):
        login = owner.set(username="operation_" + uuid4().hex, password=secrets.token_urlsafe(32))
        extra[prefix + "_URL"] = login
        monkeypatch.setenv(prefix + "_ROLE", login.username)
        monkeypatch.setenv(prefix + "_URL", login.render_as_string(hide_password=False))
    try:
        with process_role_urls(owner, tmp_path, monkeypatch) as urls:
            yield owner, urls | extra
    finally:
        with psycopg.connect(owner.render_as_string(hide_password=False), autocommit=True) as admin:
            for login in extra.values():
                if admin.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (login.username,)).fetchone():
                    identity = sql.Identifier(login.username)
                    admin.execute(sql.SQL("DROP OWNED BY {}").format(identity))
                    admin.execute(sql.SQL("DROP ROLE {}").format(identity))


async def startup(role, urls, key):
    login = urls[key]
    uri = login.render_as_string(hide_password=False)
    if role == "observer":
        records = ProviderObservationRecords(uri, login.username)
        try:
            await records.ready()
        finally:
            await records.engine.dispose()
    elif role == "verifier":
        canon = urls["KOINON_FOLDER_VERIFIER_CANON_DATABASE_URL"]
        records = FolderVerifierRecords(
            uri, login.username, canon.render_as_string(hide_password=False), canon.username
        )
        try:
            await records.ready()
            await PausedVerificationRecords(records).ready()
        finally:
            await records.close()
    else:
        engine = create_async_engine(login.set(drivername="postgresql+asyncpg"))
        try:
            async with engine.begin() as connection:
                await verify_source_process(connection, SourceProcessIdentity(role, login.username))
        finally:
            await engine.dispose()


@pytest.mark.integration
@pytest.mark.parametrize(
    ("role", "key", "required", "foreign", "failure"),
    [
        (
            "api",
            "KOINON_DATABASE_URL",
            "operation_status(text,text,text,uuid,text)",
            "next_operation()",
            ValueError,
        ),
        (
            "worker",
            "KOINON_ANSWER_PUBLISHER_DATABASE_URL",
            "next_operation()",
            "operation_status(text,text,text,uuid,text)",
            ValueError,
        ),
        (
            "verifier",
            "KOINON_FOLDER_VERIFIER_DATABASE_URL",
            "operation_candidate(uuid,text,bigint)",
            "operation_observation(uuid,text,bigint)",
            ConflictException,
        ),
        (
            "observer",
            "KOINON_PROVIDER_OBSERVATION_DATABASE_URL",
            "operation_observation(uuid,text,bigint)",
            "operation_candidate(uuid,text,bigint)",
            ObservationUnavailable,
        ),
    ],
)
async def test_readiness_requires_only_the_process_operation_privileges(
    provisioned_source_processes, role, key, required, foreign, failure
):
    owner, urls = provisioned_source_processes
    who = sql.Identifier(urls[key].username)
    required_function = sql.SQL("koinon_adoption." + required)
    other_function = sql.SQL("koinon_adoption." + foreign)
    private_column = sql.SQL("SELECT(object_id) ON koinon_adoption.operation_items")
    await startup(role, urls, key)
    with psycopg.connect(owner.render_as_string(hide_password=False), autocommit=True) as admin:
        for change, restore in (
            (
                sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM {}").format(required_function, who),
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(required_function, who),
            ),
            (
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(other_function, who),
                sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM {}").format(other_function, who),
            ),
            (
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {} WITH GRANT OPTION").format(
                    required_function, who
                ),
                sql.SQL("REVOKE GRANT OPTION FOR EXECUTE ON FUNCTION {} FROM {}").format(
                    required_function, who
                ),
            ),
            (
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO PUBLIC").format(required_function),
                sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM PUBLIC").format(required_function),
            ),
            (
                sql.SQL("GRANT USAGE ON SCHEMA koinon_adoption TO {} WITH GRANT OPTION").format(who),
                sql.SQL("REVOKE GRANT OPTION FOR USAGE ON SCHEMA koinon_adoption FROM {}").format(who),
            ),
            (
                sql.SQL("GRANT MAINTAIN ON koinon_adoption.operation_items TO {}").format(who),
                sql.SQL("REVOKE MAINTAIN ON koinon_adoption.operation_items FROM {}").format(who),
            ),
            (
                sql.SQL("GRANT {} TO {}").format(private_column, who),
                sql.SQL("REVOKE {} FROM {}").format(private_column, who),
            ),
        ):
            admin.execute(change)
            try:
                with pytest.raises(failure):
                    await startup(role, urls, key)
            finally:
                admin.execute(restore)
        await startup(role, urls, key)
        admin.execute("ALTER TABLE koinon_adoption.operation_slots RENAME TO unavailable_slots")
        with pytest.raises(failure):
            await startup(role, urls, key)


@pytest.mark.integration
async def test_claimed_process_has_no_operation_interface(provisioned_source_processes):
    owner, urls = provisioned_source_processes
    key = "KOINON_CLAIMED_DATABASE_URL"
    await startup("claimed", urls, key)
    with psycopg.connect(owner.render_as_string(hide_password=False), autocommit=True) as admin:
        admin.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION koinon_adoption.next_operation() TO {}").format(
                sql.Identifier(urls[key].username)
            )
        )
    with pytest.raises(ValueError, match="Folder operation"):
        await startup("claimed", urls, key)


@pytest.mark.integration
async def test_observer_accepts_the_previous_schema_with_its_previous_grants(source_database):
    owner, _, engine = source_database
    upgrade_sources(engine, "koinon_0093_first_replacement")
    login = owner.set(username="observer_" + uuid4().hex, password=secrets.token_urlsafe(32))
    identity = sql.Identifier(login.username)
    with psycopg.connect(owner.render_as_string(hide_password=False), autocommit=True) as admin:
        admin.execute(
            sql.SQL("CREATE ROLE {} LOGIN NOINHERIT PASSWORD {}").format(
                identity, sql.Literal(login.password)
            )
        )
        try:
            load("deploy/provision_roles.py").grant_provider_observation(admin, login.username)
            await startup("observer", {"observer": login}, "observer")
            admin.execute(
                sql.SQL(
                    "REVOKE EXECUTE ON FUNCTION koinon_adoption.paused_observation(uuid,text) FROM {}"
                ).format(identity)
            )
            with pytest.raises(ObservationUnavailable):
                await startup("observer", {"observer": login}, "observer")
        finally:
            admin.execute(sql.SQL("DROP OWNED BY {}").format(identity))
            admin.execute(sql.SQL("DROP ROLE {}").format(identity))
