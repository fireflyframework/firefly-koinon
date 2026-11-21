# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Recover accepted folder verification starts after browser or worker interruptions.

Install this additive function before provisioning API execution permission.
The previous API can continue using the 0094 functions during rollback.
"""

from alembic import op

revision = "koinon_0095_start_recovery"
down_revision = "koinon_0094_paused_operation"


def upgrade():
    op.execute("""
        CREATE FUNCTION koinon_adoption.replay_operation(
            t text, actor text, m text, client uuid, browser text, validation uuid,
            expected_revision integer, selection jsonb
        ) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER
        SET search_path=pg_catalog SET app.tenant_id='' SET app.workspace_id=''
        SET lock_timeout='2s' AS $fn$
        DECLARE h koinon_adoption.operations; status jsonb; original_request jsonb; processing jsonb;
        BEGIN
            IF t IS NULL OR actor IS NULL OR m IS NULL OR client IS NULL OR browser IS NULL OR
                validation IS NULL OR expected_revision IS NULL OR selection IS NULL THEN
                RAISE EXCEPTION 'incomplete recovery request' USING ERRCODE='23514';
            END IF;
            SELECT * INTO h FROM koinon_adoption.operations
                WHERE (tenant_id,owner_id,mapping_id,client_key)=(t,actor,m,client);
            IF NOT FOUND THEN RETURN NULL; END IF;
            -- Authorize current session and destination before disclosing even a conflict.
            status:=koinon_adoption.operation_status(t,actor,m,h.id,browser);
            processing:=h.request->'processing_policy';
            original_request:=jsonb_set(h.request,'{processing_policy}',jsonb_build_object(
                'kind',processing->'kind','routing_revision',processing->'routing_revision',
                'included_formats',processing->'included_formats'));
            IF (h.initial_validation,(h.baseline->>'mapping_revision')::integer,original_request)
                IS DISTINCT FROM (validation,expected_revision,selection) THEN
                RAISE EXCEPTION 'operation key conflict' USING ERRCODE='23514';
            END IF;
            RETURN status;
        END $fn$;
        REVOKE ALL ON FUNCTION koinon_adoption.replay_operation(text,text,text,uuid,text,uuid,integer,jsonb)
            FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError(
        "Roll back the API or repair the recovery function in a forward migration."
    )
