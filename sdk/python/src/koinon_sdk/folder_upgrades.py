# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Progress returned by the paused-folder verification API."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from koinon_sdk._base import ResponseModel


class FolderUpgradeOutput(ResponseModel):
    operation_id: UUID
    state: Literal[
        "enumerating",
        "verifying",
        "ready",
        "applied",
        "needs_review",
        "access_required",
        "canceled",
        "expired",
    ]
    total: int
    verified: int
    failed: int
    sealed: bool
    updated_at: datetime
    expires_at: datetime
    issue: str | None = None
    object_id: str | None = None
    retry_after: int | None = None


class FolderUpgradeItem(ResponseModel):
    state: Literal[
        "pending",
        "checking",
        "retrying",
        "verified",
        "stopped",
        "access_required",
        "needs_review",
        "expired",
        "canceled",
    ]
    object_id: str | None


class FolderUpgradeItemsOutput(ResponseModel):
    items: list[FolderUpgradeItem]
    next_cursor: str | None
