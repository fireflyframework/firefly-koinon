# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Check source process identities and private structural publication privileges."""

from dataclasses import dataclass

from pyfly.container import Container
from pyfly.context import ApplicationContext
from pyfly.context.lifecycle import post_construct
from pyfly.data.relational.datasource_registry import DataSourceRegistry
from pyfly.data.relational.sqlalchemy import transactional
from pyfly.data.transaction import Propagation
from sqlalchemy import text
from sqlalchemy.engine import make_url

from koinon.integrations.content_sources.database_topology import (
    check_with_timeout_recovery,
    verify_folder_databases,
)
from koinon.integrations.content_sources.operation_privileges import operation_privileges_match
from koinon.integrations.content_sources.read_repository import SourceReadRepository
from koinon.operations.process import proof_identities, verify_isolated_process_identity


@dataclass(frozen=True)
class SourceProcessIdentity:
    role: str
    username: str


async def verify_source_process(session, process: SourceProcessIdentity) -> None:
    from koinon.integrations.content_sources.structure_publication_guards import (
        ALL_SIGNATURES,
        ENTRYPOINTS,
        READ_ENTRYPOINTS,
        TABLE,
    )

    await verify_isolated_process_identity(session, process.username)
    if process.role not in {"api", "worker", "claimed", "supervisor"}:
        raise ValueError("Source process identity requires an API or worker role")
    if not await operation_privileges_match(session, process.role):
        raise ValueError("Folder operation privileges do not match the source process identity")
    allowed: set[str] = set(READ_ENTRYPOINTS)
    if process.role in {"worker", "supervisor"}:
        allowed.update(ENTRYPOINTS)
    functions = await session.execute(
        text(
            "SELECT signature,to_regprocedure('public.'||signature) IS NOT NULL,"
            "has_function_privilege(current_user,to_regprocedure('public.'||signature),'EXECUTE') "
            "FROM unnest(CAST(:signatures AS text[])) AS functions(signature)"
        ),
        {"signatures": list(ALL_SIGNATURES)},
    )
    if any(not installed or granted != (signature in allowed) for signature, installed, granted in functions):
        raise ValueError("Source process function privileges do not match its identity")
    permissions = (
        await session.execute(
            text(
                "SELECT has_table_privilege(current_user,'public.'||:table,'SELECT'),"
                "has_table_privilege(current_user,'public.'||:table,"
                "'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),"
                "EXISTS(SELECT FROM pg_attribute a WHERE a.attrelid=to_regclass('public.'||:table) "
                "AND a.attnum>0 AND NOT a.attisdropped AND "
                "has_column_privilege(current_user,a.attrelid,a.attnum,'INSERT,UPDATE,REFERENCES'))"
            ),
            {"table": TABLE},
        )
    ).one()
    if tuple(permissions) != (True, False, False):
        raise ValueError("Source process requires read-only access to private structure records")


class SourceProcessReadiness:
    def __init__(
        self,
        repository: SourceReadRepository,
        process: SourceProcessIdentity,
        container: Container,
        datasources: DataSourceRegistry,
    ):
        self.repository = repository
        self.process = process
        self.container, self.datasources = container, datasources

    @post_construct
    async def check(self):
        await check_with_timeout_recovery(self._check_once)

    @transactional(read_only=True, read_from_primary=True, propagation=Propagation.REQUIRES_NEW)
    async def _check_once(self):
        primary = self.repository._require_session()
        await verify_source_process(primary, self.process)
        sources = []
        for name in ("canon.settings", "structured.settings"):
            if self.container.contains(name):
                settings = self.container.resolve_by_name(name)
                sources.append(self.datasources.get(settings.datasource_name))
        await verify_folder_databases(primary, sources)


def register_source_process(context: ApplicationContext) -> None:
    role = context.config.get("koinon.process.role")
    identities = proof_identities(context.config)
    if role not in identities:
        raise ValueError("Source process identity requires a known process role")
    username = identities[role]
    try:
        primary = make_url(context.config.get("pyfly.data.relational.url", ""))
    except Exception:
        raise ValueError("Source process identity requires its primary database connection") from None
    if primary.get_backend_name() != "postgresql" or primary.username != username:
        raise ValueError("Source process identity does not match its primary database connection")
    context.container.register_instance(SourceProcessIdentity, SourceProcessIdentity(role, username))
    context.register_bean(SourceProcessReadiness)
