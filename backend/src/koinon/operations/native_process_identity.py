# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Mandatory startup checks on the actual native connections of a restricted worker."""

import asyncio

from pyfly.context.lifecycle import post_construct
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from sqlalchemy import text

from koinon.operations.process import verify_isolated_process_identity

# Ownership survives REVOKE. Check dependencies in this database as well as the database owner.
_OWNS_OBJECT_OR_CAN_CREATE = text("""
    SELECT db.datdba = role.oid
        OR pg_catalog.has_database_privilege(role.oid, db.oid, 'CREATE')
        OR EXISTS (
            SELECT FROM pg_catalog.pg_shdepend dep
            WHERE dep.dbid = db.oid AND dep.refclassid = 'pg_catalog.pg_authid'::regclass
              AND dep.refobjid = role.oid AND dep.deptype = 'o'
        )
        OR EXISTS (
            SELECT FROM pg_catalog.pg_namespace ns
            WHERE pg_catalog.has_schema_privilege(role.oid, ns.oid, 'CREATE')
              AND ns.nspname !~ '^pg_(temp|toast_temp)_[0-9]+$'
        )
    FROM pg_catalog.pg_database db, pg_catalog.pg_roles role
    WHERE db.datname = current_database() AND role.rolname = current_user
""")


class ClaimedNativeIdentityReadiness:
    def __init__(self, datasource_registry: DataSourceRegistry):
        self.sources = datasource_registry

    @post_construct
    async def check(self):
        for domain in ("canon", "structured"):
            source = self.sources.get(domain)
            for target in (source, source.replica):
                if target is None:
                    continue
                message = f"Unsafe claimed native database identity for {target.qualified_name}"
                username = target.engine.url.username
                if target.engine.dialect.name != "postgresql" or not username:
                    raise ValueError(message)
                async with asyncio.timeout(5), target.engine.connect() as connection:
                    try:
                        await verify_isolated_process_identity(connection, username)
                    except ValueError:
                        raise ValueError(message) from None
                    if await connection.scalar(_OWNS_OBJECT_OR_CAN_CREATE):
                        raise ValueError(message)
