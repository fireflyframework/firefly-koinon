# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Verify the database interface presented to each durable folder operation process."""

from sqlalchemy import text

# The provisioner installs these privileges. Startup checks the actual login independently.
_INTERFACES = {
    "api": (
        "begin_paused(text,text,text,uuid,uuid,text,text,jsonb,integer)",
        "consume_paused(uuid,text,text,text,uuid,uuid,text,text,jsonb)",
        "population(text,text,text,jsonb,integer)",
        "authorize_upgrade(text,text,text,text,integer)",
        "start_operation(text,text,text,uuid,uuid,text,jsonb,integer,integer)",
        "replay_operation(text,text,text,uuid,text,uuid,integer,jsonb)",
        "operation_status(text,text,text,uuid,text)",
        "operation_items_page(text,text,text,uuid,text,text,integer)",
        "cancel_operation(text,text,text,uuid,text)",
        "renew_operation(uuid,text,text,text,uuid,text,jsonb)",
        "consume_operation(uuid,text,text,text,uuid,text,jsonb,text)",
    ),
    "worker": (
        "next_operation()",
        "enumerate_operation(uuid,integer)",
        "claim_operation(uuid)",
        "fail_operation_item(uuid,text,bigint,text)",
    ),
    "verifier": (
        "paused_candidate(uuid,text)",
        "paused_workbook(uuid,text)",
        "finish_paused(uuid,text,jsonb,jsonb,text,text,text,bigint)",
        "workbook_manifest(text,text,text,text,text,integer)",
        "verifier_candidate(text,text,text,text,text,integer)",
        "finish_verification(text,text,text,text,text,integer,jsonb,jsonb,text,text,text,bigint)",
        "operation_candidate(uuid,text,bigint)",
        "operation_workbook(uuid,text,bigint)",
        "finish_operation_item(uuid,text,bigint,jsonb,jsonb,text,text,text,bigint,timestamptz)",
    ),
    "observer": (
        "provider_observation(text,text,text,text,text,integer)",
        "paused_observation(uuid,text)",
        "operation_observation(uuid,text,bigint)",
    ),
    "claimed": (),
}


_OPERATION_PRIVILEGES = text("""
    WITH namespace AS (
        SELECT oid FROM pg_catalog.pg_namespace WHERE nspname='koinon_adoption'
    ), functions AS (
        SELECT p.oid,p.proname,p.proowner,p.proacl
        FROM pg_catalog.pg_proc p JOIN namespace n ON n.oid=p.pronamespace
    ), relations AS (
        SELECT c.oid,c.relname,c.relkind FROM pg_catalog.pg_class c JOIN namespace n ON n.oid=c.relnamespace
        WHERE c.relkind IN ('r','p','v','m','f')
    ), expected AS (
        SELECT CASE WHEN has_schema_privilege(n.oid,'USAGE')
                    THEN to_regprocedure('koinon_adoption.' || signature)::oid END AS oid
        FROM namespace n CROSS JOIN unnest(CAST(:signatures AS text[])) AS e(signature)
    )
    SELECT CASE WHEN NOT EXISTS (SELECT FROM relations WHERE starts_with(relname,'operation'))
                 AND NOT EXISTS (SELECT FROM functions WHERE position('operation' IN proname)>0)
                THEN true
           ELSE NOT EXISTS (
                SELECT unnest(ARRAY['operations','operation_epochs','operation_tenants','operation_items',
                                    'operation_slots','operation_receipts','operation_sessions'])
                EXCEPT SELECT relname::text FROM relations WHERE relkind='r'
            )
            AND EXISTS (SELECT FROM namespace WHERE has_schema_privilege(oid,'USAGE')=:requires_usage
                          AND NOT has_schema_privilege(oid,'CREATE,USAGE WITH GRANT OPTION')
                          AND NOT has_schema_privilege('public',oid,'USAGE,CREATE'))
            AND NOT EXISTS (SELECT FROM expected WHERE oid IS NULL)
            AND NOT EXISTS (
                SELECT FROM functions p WHERE
                    has_function_privilege(p.oid,'EXECUTE') <>
                        EXISTS (SELECT FROM expected e WHERE e.oid=p.oid)
                    OR has_function_privilege(p.oid,'EXECUTE WITH GRANT OPTION')
                    OR has_function_privilege('public',p.oid,'EXECUTE')
            )
            AND NOT EXISTS (
                SELECT FROM expected e JOIN functions p ON p.oid=e.oid
                CROSS JOIN LATERAL aclexplode(p.proacl) g
                WHERE g.grantee<>p.proowner AND g.grantee<>to_regrole(quote_ident(current_user))
            )
            AND NOT EXISTS (
                SELECT FROM relations WHERE has_any_column_privilege(oid,'SELECT,INSERT,UPDATE,REFERENCES')
                    OR has_table_privilege(oid,'DELETE,TRUNCATE,TRIGGER,MAINTAIN')
            )
           END
""")


async def operation_privileges_match(connection, role: str) -> bool:
    signatures = _INTERFACES["worker" if role == "supervisor" else role]
    authorized = await connection.scalar(
        _OPERATION_PRIVILEGES, {"signatures": list(signatures), "requires_usage": bool(signatures)}
    )
    return authorized is True
