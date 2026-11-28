# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A claimed worker must reject excessive native database authority during startup."""

from uuid import uuid4

import pytest
from psycopg import sql
from pyfly.container.exceptions import BeanCreationException
from sqlalchemy.engine import make_url
from test_answer_proof_process import claimed_login_database as claimed_login_database
from test_answer_proof_process import configuration
from test_role_composition import config

from koinon.app import create_application


@pytest.mark.integration
@pytest.mark.parametrize(
    "domain,privilege",
    [
        ("canon", "superuser"),
        ("structured", "owner"),
        ("canon", "bypassrls"),
        ("structured", "membership"),
        ("canon", "replica"),
    ],
)
async def test_claimed_startup_refuses_unsafe_native_role(
    domain, privilege, claimed_login_database, tmp_path
):
    primary, executor, admin = claimed_login_database
    native = "native_" + uuid4().hex[:12]
    role = sql.Identifier(native)
    admin.execute(sql.SQL("CREATE ROLE {} LOGIN NOINHERIT").format(role))
    try:
        if privilege == "owner":
            admin.execute(sql.SQL("CREATE SCHEMA AUTHORIZATION {}").format(role))
        elif privilege == "bypassrls":
            admin.execute(sql.SQL("ALTER ROLE {} BYPASSRLS").format(role))
        elif privilege == "membership":
            admin.execute(sql.SQL("GRANT pg_read_all_data TO {}").format(role))
        username = admin.info.user if privilege in {"superuser", "replica"} else native
        url = make_url(primary).set(username=username).render_as_string(hide_password=False)
        settings = configuration("claimed", executor)
        settings["koinon"]["answers"]["release_proofs"]["executor_role"] = executor
        settings["koinon"].update(config()["koinon"])
        settings["koinon"]["storage"] = {
            area: {"root": str(tmp_path / area)} for area in ("documents", "structured")
        }
        settings["pyfly"]["data"]["relational"].update(
            url=primary,
            datasources={
                name: {"url": url if name == domain else primary} for name in ("canon", "structured")
            },
            **{"ddl-auto": "none"},
        )
        identity = domain
        if privilege == "replica":
            settings["pyfly"]["data"]["relational"]["datasources"][domain] = {
                "url": primary,
                "read-replica": {"url": url},
            }
            identity += ".replica"
        context = create_application(settings, role="claimed").state.context
        try:
            message = f"Unsafe claimed native database identity for {identity}"
            with pytest.raises(BeanCreationException, match=message):
                await context.start()
        finally:
            await context.stop()
    finally:
        admin.execute(sql.SQL("DROP OWNED BY {}").format(role))
        admin.execute(sql.SQL("DROP ROLE {}").format(role))
