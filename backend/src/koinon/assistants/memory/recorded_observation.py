# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Compare current local authorization material inside PostgreSQL without returning its bodies."""

import json

from sqlalchemy import Text, cast, func, literal, select, text, union_all
from sqlalchemy.dialects.postgresql import aggregate_order_by

from koinon.assistants.memory.mappers import MAX_MATERIAL_BYTES, MAX_MATERIAL_ROWS
from koinon.evidence.access import unavailable

# These are the row sets used by the original current-result authority stamp.
# Remembered dependencies also contribute their current grant and result identities.
_CURRENT = frozenset(
    {
        "deployment",
        "membership",
        "current_run",
        "current_result",
        "thread",
        "entry",
        "binding",
        "curated_state",
        "curated_root",
        "token",
        "application",
        "registration",
    }
)


async def recorded_ancestry(session, tenant, assets):
    """Require every selected catalog/curated root to reach an actual tenant root in 32 links."""
    if not assets:
        return ()
    if session.get_bind().dialect.name != "postgresql" or len(assets) > 512:
        raise unavailable()
    statement = text("""
        WITH RECURSIVE requested AS MATERIALIZED (
            SELECT value AS id FROM jsonb_array_elements_text(CAST(:assets AS jsonb))
        ), starts AS MATERIALIZED (
            SELECT id FROM requested UNION
            SELECT source_asset_id FROM koinon_curated_source_roots
              WHERE tenant_id=:tenant AND item_id IN (SELECT id FROM requested)
            LIMIT 10001
        ), walk(id,parent_id,depth) AS (
            SELECT c.id,c.parent_id,0 FROM lattice_catalog c JOIN starts USING(id) WHERE c.tenant_id=:tenant
            UNION
            SELECT p.id,p.parent_id,w.depth+1 FROM walk w JOIN lattice_catalog p
              ON p.id=w.parent_id AND p.tenant_id=:tenant WHERE w.depth<32
        ), identities AS MATERIALIZED (
            SELECT DISTINCT id,parent_id FROM walk LIMIT 10001
        )
        SELECT CASE WHEN (SELECT count(*) FROM starts)<=10000
            AND (SELECT count(*) FROM identities)<=10000
            AND NOT EXISTS(SELECT FROM starts s WHERE NOT EXISTS(SELECT FROM identities i WHERE i.id=s.id))
            AND NOT EXISTS(SELECT FROM identities i WHERE i.parent_id IS NOT NULL AND
                NOT EXISTS(SELECT FROM identities p WHERE p.id=i.parent_id))
            AND NOT EXISTS(SELECT FROM walk WHERE depth=32 AND parent_id IS NOT NULL)
        THEN (SELECT coalesce(array_agg(id),'{}') FROM identities) END
    """)
    ids = await session.scalar(statement, {"assets": json.dumps(assets), "tenant": tenant})
    if ids is None:
        raise unavailable()
    return tuple(ids)


async def recorded_current_digest(session, statements, *, recipient=False):
    if session.get_bind().dialect.name != "postgresql":
        raise unavailable()
    rows = []
    for statement in statements:
        columns = tuple(statement.selected_columns)
        tag = columns[0].value
        if (
            tag in _CURRENT
            or tag.startswith("caller/")
            or (recipient and tag in {"reader/membership", "egress_release"})
        ):
            rows.append(
                statement.with_only_columns(
                    *(value.label(f"field_{i}") for i, value in enumerate(columns)),
                    maintain_column_froms=True,
                )
            )
    observations = union_all(*rows).limit(MAX_MATERIAL_ROWS + 1).cte("recorded_authority")
    values = (
        select(cast(func.jsonb_build_array(*observations.c), Text).label("value"))
        .cte("recorded_values")
        .prefix_with("MATERIALIZED")
    )
    within_budget = (
        select(
            (func.count() <= MAX_MATERIAL_ROWS)
            & (func.coalesce(func.sum(func.octet_length(values.c.value)), 0) <= MAX_MATERIAL_BYTES)
        )
        .select_from(values)
        .scalar_subquery()
    )
    digests = (
        select(func.encode(func.sha256(func.convert_to(values.c.value, "UTF8")), "hex").label("digest"))
        .where(within_budget)
        .cte("recorded_digests")
    )
    joined = func.string_agg(digests.c.digest, aggregate_order_by(literal(""), digests.c.digest))
    result = await session.scalar(select(func.encode(func.sha256(func.convert_to(joined, "UTF8")), "hex")))
    if result is None:
        raise unavailable()
    return result
