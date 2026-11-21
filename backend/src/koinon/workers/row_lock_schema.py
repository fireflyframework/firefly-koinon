# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Database metadata for the executor's column-level row-lock privilege."""

from typing import cast

from sqlalchemy import Boolean, CheckConstraint, Column, Table
from sqlalchemy.orm import DeclarativeBase


def executor_lockable[T: type[DeclarativeBase]](entity: T) -> T:
    # The executor can lock a row by holding UPDATE on this always-null column.
    # Only the table needs it. ORM reads and writes do not carry this privilege marker.
    table = cast(Table, entity.__table__)
    table.append_column(Column("executor_row_lock", Boolean(), nullable=True))
    table.append_constraint(CheckConstraint("executor_row_lock IS NULL", name="ck_executor_row_lock_null"))
    return entity
