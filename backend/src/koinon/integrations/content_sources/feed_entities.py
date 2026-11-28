# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Persistence models for the durable per-mapping change feed."""

from dataclasses import dataclass, field
from datetime import datetime

from pyfly.data.relational.sqlalchemy import Base
from sqlalchemy import BigInteger, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column


class SourceFeedUsage(Base):
    __tablename__ = "koinon_content_feed_usage"

    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    unresolved: Mapped[int] = mapped_column(BigInteger, server_default="0")
    reserved_bytes: Mapped[int] = mapped_column(BigInteger, server_default="0")


class SourceFeedState(Base):
    __tablename__ = "koinon_content_feed_states"

    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    mapping_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    policy_id: Mapped[str] = mapped_column(String(64))
    scope_sha256: Mapped[str] = mapped_column(String(64))
    epoch: Mapped[int] = mapped_column(BigInteger)
    cycle: Mapped[int] = mapped_column(BigInteger)
    revision: Mapped[int] = mapped_column(BigInteger)
    sequence: Mapped[int] = mapped_column(BigInteger)
    mode: Mapped[str] = mapped_column(String(16))
    resume_ciphertext: Mapped[bytes | None]
    committed_ciphertext: Mapped[bytes | None]
    baseline_generation: Mapped[int | None]
    baseline_run_id: Mapped[str | None] = mapped_column(String(64))
    terminal_page_id: Mapped[str | None] = mapped_column(String(64))
    raw_count: Mapped[int] = mapped_column(BigInteger, server_default="0")
    outstanding: Mapped[int] = mapped_column(BigInteger, server_default="0")
    reserved_bytes: Mapped[int] = mapped_column(BigInteger, server_default="0")
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SourceFeedPage(Base):
    __tablename__ = "koinon_content_feed_pages"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    mapping_id: Mapped[str] = mapped_column(String(64))
    policy_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(String(64))
    epoch: Mapped[int] = mapped_column(BigInteger)
    cycle: Mapped[int] = mapped_column(BigInteger)
    sequence: Mapped[int] = mapped_column(BigInteger)
    revision: Mapped[int] = mapped_column(BigInteger)
    input_digest: Mapped[str] = mapped_column(String(64))
    response_digest: Mapped[str] = mapped_column(String(64))
    result_digest: Mapped[str] = mapped_column(String(64))
    events_ciphertext: Mapped[bytes]
    raw_count: Mapped[int]
    terminal: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SourceFeedResolution(Base):
    __tablename__ = "koinon_content_feed_resolutions"

    page_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    mapping_id: Mapped[str] = mapped_column(String(64))
    epoch: Mapped[int] = mapped_column(BigInteger)
    cycle: Mapped[int] = mapped_column(BigInteger)
    sequence: Mapped[int] = mapped_column(BigInteger)
    item_id: Mapped[str] = mapped_column(String(1024))
    event_kind: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(24))
    object_id: Mapped[str | None] = mapped_column(String(64))
    generation: Mapped[int | None]
    blocks_publication: Mapped[bool]
    blocks_read: Mapped[bool]
    affects_descendants: Mapped[bool]
    attempts: Mapped[int] = mapped_column(server_default="0")
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str | None] = mapped_column(String(24))
    observation_id: Mapped[str | None] = mapped_column(String(64))
    work_id: Mapped[str | None] = mapped_column(String(64))


class SourceFeedExpansion(Base):
    __tablename__ = "koinon_content_feed_expansions"

    tenant_id: Mapped[str] = mapped_column(String(64))
    mapping_id: Mapped[str] = mapped_column(String(64))
    page_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    folder_id: Mapped[str] = mapped_column(String(1024))
    position: Mapped[int] = mapped_column(BigInteger, server_default="0")
    resume_ciphertext: Mapped[bytes | None]
    complete: Mapped[bool] = mapped_column(server_default="false")


@dataclass(frozen=True, slots=True)
class ExpansionCheckpoint:
    receipt_id: str
    ordinal: int
    folder_id: str
    kind: str
    position: int
    resume_ciphertext: bytes | None = field(repr=False)


@dataclass(frozen=True, slots=True)
class RecoveryPage:
    settled: int
    next_position: tuple[int, int, int, int] | None
