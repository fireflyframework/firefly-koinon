# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Shared identities and provenance across both knowledge domains."""

from datetime import UTC, datetime

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import (
    DDL,
    JSON,
    BigInteger,
    CheckConstraint,
    FetchedValue,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from koinon.catalog.system_guards import system_space_guards
from koinon.workers.row_lock_schema import executor_lockable

INTERNAL_METADATA_KEYS = frozenset(
    {"_koinon_lifecycle", "_koinon_intake", "_koinon_external_review", "_koinon_processing"}
)


@executor_lockable
class Tenant(Base):
    __tablename__ = "lattice_tenants"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


class CatalogEntry(Base):
    __tablename__ = "lattice_catalog"
    __mapper_args__ = {"eager_defaults": True}
    __table_args__ = (
        Index("ix_lattice_scope_kind", "tenant_id", "workspace_id", "kind"),
        UniqueConstraint("tenant_id", "system_key", name="uq_catalog_system_key"),
        CheckConstraint(
            "system_key IS NULL OR (installation_run_id IS NOT NULL AND ("
            "(kind='workspace' AND parent_id IS NULL AND workspace_id=id AND project_id IS NULL) OR "
            "(kind='project' AND parent_id IS NOT NULL AND workspace_id IS NOT NULL AND project_id=id) OR "
            "(kind IN ('collection','corpus') AND parent_id IS NOT NULL "
            "AND workspace_id IS NOT NULL AND project_id IS NOT NULL)))",
            name="ck_catalog_system_folder",
        ),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("lattice_tenants.id"), index=True)
    workspace_id: Mapped[str | None] = mapped_column(String(64), index=True)
    project_id: Mapped[str | None] = mapped_column(String(64), index=True)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("lattice_catalog.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(String(4000), default="")
    status: Mapped[str] = mapped_column(String(32), default="ready")
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[str] = mapped_column(String(512))
    updated_by: Mapped[str] = mapped_column(String(512), default="")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))
    system_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    installation_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    mutation_revision: Mapped[int] = mapped_column(
        BigInteger, server_default=text("1"), server_onupdate=FetchedValue()
    )


@executor_lockable
class Membership(Base):
    __tablename__ = "lattice_memberships"
    __table_args__ = (
        UniqueConstraint("subject", "tenant_id", "workspace_id", name="uq_lattice_membership_scope"),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    subject: Mapped[str] = mapped_column(String(512), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("lattice_tenants.id"), index=True)
    workspace_id: Mapped[str | None] = mapped_column(ForeignKey("lattice_catalog.id"), nullable=True)
    role: Mapped[str] = mapped_column(String(32))
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


class AuditEvent(Base):
    __tablename__ = "lattice_audit"
    __table_args__ = (Index("ix_catalog_audit_resource", "resource_id"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("lattice_tenants.id"), index=True)
    subject: Mapped[str] = mapped_column(String(512))
    action: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


for dialect in ("sqlite", "postgresql"):
    for statement in system_space_guards(dialect):
        event.listen(CatalogEntry.__table__, "after_create", DDL(statement).execute_if(dialect=dialect))

# Register database-owned history for direct metadata users as well as package scanning.
from koinon.catalog import history_entities as history_entities  # noqa: E402
