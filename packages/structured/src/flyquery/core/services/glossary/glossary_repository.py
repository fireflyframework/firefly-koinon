# Copyright 2024-2026 Firefly Software Foundation
# Modifications Copyright 2026 Firefly Software Foundation
# Modifications Copyright 2026 Firefly Software Foundation
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Async SQLAlchemy repository for flyquery_glossary_terms."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from pyfly.container import repository
from pyfly.data.transaction import infrastructure_unit

from flyquery.core.services.glossary.authored import (
    GlossaryWriteScope,
    authored_term,
    committed_term,
    issue_receipt,
)
from flyquery.core.services.glossary.errors import (
    GlossaryPayloadInvalid,
    GlossaryRevisionConflict,
    GlossaryTermExists,
)
from flyquery.core.services.metadata_provenance import record_metadata_result
from flyquery.data import StructuredSessions, unwrap_sessions

_JSON_COLS = ("synonyms_json", "tags_json", "related_columns_json", "related_metrics_json")


def _dumps_json_cols(fields: dict[str, Any]) -> dict[str, Any]:
    out = dict(fields)
    for col in _JSON_COLS:
        if col in out and not isinstance(out[col], str):
            out[col] = json.dumps(out[col])
    return out


@repository(name="structured.GlossaryRepository")
class GlossaryRepository:
    """Repository over ``flyquery_glossary_terms``.

    UQ constraint: (workspace_id, term) — enforced at DB level.
    """

    def __init__(self, session: StructuredSessions) -> None:
        self._factory = unwrap_sessions(session)

    async def create(self, *, authoring: GlossaryWriteScope | None = None, **fields: Any) -> dict[str, Any]:
        """Insert a new glossary term and return the full record."""
        if authoring is not None and (
            authoring.receipt is not None
            or (authoring.tenant, authoring.workspace) != (fields["tenant_id"], str(fields["workspace_id"]))
            or authoring.descriptor.members[0].action != "create"
            or authoring.descriptor.members[0].document()["changes"]
            != {key: value for key, value in fields.items() if key not in {"tenant_id", "workspace_id"}}
        ):
            raise GlossaryPayloadInvalid("Workspace authorship requires a scoped creation descriptor")
        fields = _dumps_json_cols(fields)
        async with infrastructure_unit(self._factory) as s:
            if authoring is not None:
                replay = await committed_term(s, authoring)
                if replay is not None:
                    return replay
            fields["id"] = authoring.descriptor.entity_id(0) if authoring is not None else uuid.uuid4()
            result = await s.execute(
                sa.text(
                    """
                    INSERT INTO flyquery_glossary_terms
                        (id, tenant_id, workspace_id, term, definition,
                         synonyms_json, tags_json, related_columns_json, related_metrics_json)
                    VALUES
                        (:id, :tenant_id, :workspace_id, :term, :definition,
                         CAST(:synonyms_json AS jsonb), CAST(:tags_json AS jsonb),
                         CAST(:related_columns_json AS jsonb), CAST(:related_metrics_json AS jsonb))
                    ON CONFLICT (workspace_id, term) DO NOTHING
                    RETURNING id, tenant_id, workspace_id, term, definition,
                              synonyms_json, tags_json, related_columns_json, related_metrics_json,
                              created_at, updated_at
                    """
                ),
                fields,
            )
            row = result.mappings().one_or_none()
            if row is None:
                raise GlossaryTermExists()
            if authoring is not None:
                receipt = await issue_receipt(s, row["id"], authoring, {})
                await s.execute(
                    sa.text("UPDATE flyquery_glossary_terms SET source_provenance_id=:receipt WHERE id=:id"),
                    {"id": row["id"], "receipt": receipt},
                )
                return await record_metadata_result(s, authoring.descriptor, 0, provenance_id=receipt)
            return dict(row)

    async def list(
        self,
        tenant_id: str,
        workspace_id: uuid.UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Return glossary terms for a workspace, paginated."""
        async with infrastructure_unit(self._factory) as s:
            result = await s.execute(
                sa.text(
                    """
                    SELECT id, tenant_id, workspace_id, term, definition,
                           synonyms_json, tags_json, related_columns_json, related_metrics_json,
                           created_at, updated_at
                    FROM flyquery_glossary_terms
                    WHERE tenant_id = :tenant_id AND workspace_id = :workspace_id
                    ORDER BY term
                    LIMIT :lim OFFSET :off
                    """
                ),
                {"tenant_id": tenant_id, "workspace_id": workspace_id, "lim": limit, "off": offset},
            )
            return [dict(row) for row in result.mappings().all()]

    async def get(self, term_id: uuid.UUID) -> dict[str, Any] | None:
        """Fetch a single glossary term by primary key."""
        async with infrastructure_unit(self._factory) as s:
            result = await s.execute(
                sa.text(
                    """
                    SELECT id, tenant_id, workspace_id, term, definition,
                           synonyms_json, tags_json, related_columns_json, related_metrics_json,
                           created_at, updated_at
                    FROM flyquery_glossary_terms WHERE id = :id
                    """
                ),
                {"id": term_id},
            )
            row = result.mappings().one_or_none()
            return dict(row) if row else None

    async def update(
        self,
        term_id: uuid.UUID,
        *,
        expected_updated_at: datetime | None = None,
        authoring: GlossaryWriteScope | None = None,
        **fields: Any,
    ) -> dict[str, Any]:
        """Sparse-update a glossary term and return the updated record."""
        if authoring is not None:
            if (
                authoring.descriptor.members[0].action != "update"
                or not fields
                or authoring.descriptor.members[0].document()["changes"] != fields
            ):
                raise GlossaryPayloadInvalid("Supply a nonempty scoped glossary update")
            async with infrastructure_unit(self._factory) as session:
                replay = await committed_term(session, authoring)
                if replay is not None:
                    return replay
                await self._current_authored(session, term_id, authoring, expected_updated_at)
                current = await self.get(term_id)
                if current is not None and all(current[key] == value for key, value in fields.items()):
                    return await record_metadata_result(
                        session, authoring.descriptor, 0, provenance_id=authoring.receipt
                    )
                receipt = await issue_receipt(session, term_id, authoring, fields)
                await self._update(term_id, expected_updated_at, {**fields, "source_provenance_id": receipt})
                return await record_metadata_result(session, authoring.descriptor, 0, provenance_id=receipt)
        return await self._update(term_id, expected_updated_at, fields)

    async def _current_authored(self, session, term_id, scope, expected_updated_at):
        # Lock the scoped row before inspecting the immutable receipt and executing the mutation.
        await session.execute(
            sa.text(
                "SELECT id FROM flyquery_glossary_terms WHERE id=:id AND tenant_id=:tenant "
                "AND workspace_id=:workspace FOR UPDATE"
            ),
            {"id": term_id, "tenant": scope.tenant, "workspace": uuid.UUID(scope.workspace)},
        )
        row = await authored_term(session, scope.tenant, uuid.UUID(scope.workspace), term_id)
        if (
            row is None
            or row["source_provenance_id"] != scope.receipt
            or row["updated_at"] != expected_updated_at
        ):
            raise GlossaryRevisionConflict()
        return row

    async def _update(self, term_id, expected_updated_at, fields):
        if not fields:
            row = await self.get(term_id)
            if row is None or expected_updated_at is not None and row["updated_at"] != expected_updated_at:
                raise GlossaryRevisionConflict()
            return row
        fields = _dumps_json_cols(fields)
        sets = []
        for k in fields:
            if k in _JSON_COLS:
                sets.append(f"{k} = CAST(:{k} AS jsonb)")
            else:
                sets.append(f"{k} = :{k}")
        sets.append("updated_at = GREATEST(clock_timestamp(), updated_at + interval '1 microsecond')")
        set_clause = ", ".join(sets)
        condition = " AND updated_at = :expected_updated_at" if expected_updated_at is not None else ""
        async with infrastructure_unit(self._factory) as s:
            result = await s.execute(
                sa.text(
                    f"""
                    UPDATE flyquery_glossary_terms
                    SET {set_clause}
                    WHERE id = :id{condition}
                    RETURNING id, tenant_id, workspace_id, term, definition,
                              synonyms_json, tags_json, related_columns_json, related_metrics_json,
                              created_at, updated_at
                    """
                ),
                {
                    "id": term_id,
                    **fields,
                    **(
                        {"expected_updated_at": expected_updated_at}
                        if expected_updated_at is not None
                        else {}
                    ),
                },
            )
            row = result.mappings().one_or_none()
            if row is None:
                raise GlossaryRevisionConflict()
            return dict(row)

    async def delete(
        self,
        term_id: uuid.UUID,
        *,
        expected_updated_at: datetime | None = None,
        authoring: GlossaryWriteScope | None = None,
    ) -> None:
        """Hard-delete a glossary term."""
        async with infrastructure_unit(self._factory) as s:
            if authoring is not None:
                from flyquery.core.services.metadata_provenance import lock_metadata_operation

                descriptor = authoring.descriptor
                if descriptor.members[0].action != "delete" or descriptor.entity_id(0) != term_id:
                    raise GlossaryRevisionConflict()
                await lock_metadata_operation(s, descriptor)
                result = await s.execute(
                    sa.text("SELECT public.koinon_delete_metadata(CAST(:request AS jsonb))"),
                    {"request": json.dumps(descriptor.request_document())},
                )
                if result.scalar_one() != term_id:
                    raise GlossaryRevisionConflict()
                return
            condition = " AND updated_at = :expected_updated_at" if expected_updated_at is not None else ""
            result = await s.execute(
                sa.text("DELETE FROM flyquery_glossary_terms WHERE id = :id" + condition + " RETURNING id"),
                {
                    "id": term_id,
                    **(
                        {"expected_updated_at": expected_updated_at}
                        if expected_updated_at is not None
                        else {}
                    ),
                },
            )
            if expected_updated_at is not None and result.scalar_one_or_none() is None:
                raise GlossaryRevisionConflict()
