# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Private delegated grants; never use the importing account as a reader identity."""

from datetime import UTC, datetime

from pyfly.data.relational.sqlalchemy import Base, UtcDateTime
from sqlalchemy import (
    DDL,
    JSON,
    CheckConstraint,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column

from koinon.workers.row_lock_schema import executor_lockable


@executor_lockable
class PersonalSourceConnection(Base):
    __tablename__ = "koinon_content_connections"
    __table_args__ = (
        Index("ix_content_connection_owner", "tenant_id", "owner"),
        UniqueConstraint("tenant_id", "owner", "id", name="uq_content_connection_tenant_owner"),
        CheckConstraint("provider in ('sharepoint','onedrive','google_drive')", name="ck_content_provider"),
        CheckConstraint(
            "status in ('pending','connected','reconnect_required','disconnected')",
            name="ck_content_status",
        ),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("lattice_tenants.id"), index=True)
    owner: Mapped[str] = mapped_column(String(512))
    provider: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="pending")
    revision: Mapped[int] = mapped_column(default=1)
    config_fingerprint: Mapped[str] = mapped_column(String(64), default="")
    external_subject: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    external_tenant: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    issuer: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    secret_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    refresh_operation: Mapped[str | None] = mapped_column(String(64), nullable=True)
    refresh_expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))


# PostgreSQL fresh schemas install the same private predicate as revision 0086.
event.listen(
    PersonalSourceConnection.__table__,
    "after_create",
    DDL("""
        CREATE OR REPLACE FUNCTION public.koinon_source_credential_present(
            p_connection_id text, p_tenant_id text, p_owner text
        ) RETURNS boolean LANGUAGE sql STABLE STRICT SECURITY DEFINER
        SET search_path=pg_catalog AS $fn$
            SELECT EXISTS (
                SELECT 1 FROM public.koinon_content_connections AS c
                WHERE c.id=p_connection_id AND c.tenant_id=p_tenant_id AND c.owner=p_owner
                  AND c.secret_ciphertext IS NOT NULL
            )
        $fn$
    """).execute_if(dialect="postgresql"),
)
event.listen(
    PersonalSourceConnection.__table__,
    "after_create",
    DDL(
        "REVOKE ALL ON FUNCTION public.koinon_source_credential_present(text,text,text) FROM PUBLIC"
    ).execute_if(dialect="postgresql"),
)


class SourceAuthorizationChallenge(Base):
    __tablename__ = "koinon_content_authorizations"
    __table_args__ = (
        CheckConstraint(
            "status in ('pending','exchanging','completed')", name="ck_content_authorization_status"
        ),
    )
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("koinon_content_connections.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("lattice_tenants.id"), index=True)
    owner: Mapped[str] = mapped_column(String(512))
    session_hash: Mapped[str] = mapped_column(String(64))
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    config_fingerprint: Mapped[str] = mapped_column(String(64))
    connection_revision: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(24), default="pending")
    secret_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime(), index=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), default=lambda: datetime.now(UTC))
