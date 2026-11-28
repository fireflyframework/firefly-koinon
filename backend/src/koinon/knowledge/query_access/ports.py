# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
from abc import ABC, abstractmethod
from dataclasses import dataclass

from pyfly.kernel import ConflictException, ForbiddenException


@dataclass(frozen=True)
class QueryPolicy:
    enabled: bool
    revision: int

    def require_enabled(self, revision: int | None = None) -> None:
        if not self.enabled or revision is not None and self.revision != revision:
            raise ForbiddenException(
                "Direct SQL access is unavailable for this workspace", code="direct_sql_forbidden"
            )

    def change(self, enabled: bool, expected: int) -> bool:
        if expected == self.revision:
            return enabled != self.enabled
        if self.enabled == enabled and expected + 1 == self.revision:
            return False
        raise ConflictException(
            "Workspace query access changed. Reload and try again.", code="WORKSPACE_QUERY_ACCESS_CHANGED"
        )


class WorkspaceQueryPolicyPort(ABC):
    @abstractmethod
    async def read(self, actor: str, tenant: str, native_workspace: str) -> QueryPolicy: ...

    @abstractmethod
    async def update(
        self, actor: str, tenant: str, workspace: str, native_workspace: str, enabled: bool, expected: int
    ) -> QueryPolicy: ...

    @abstractmethod
    async def confirm(
        self, actor: str, tenant: str, native_workspace: str, revision: int, *, publication: bool
    ) -> None: ...
