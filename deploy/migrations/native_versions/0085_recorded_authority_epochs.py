# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Detect a grant withdrawn and restored during a source-bearing historical read."""

from alembic import op

revision = "koinon_0085_recorded_authority"
down_revision = "koinon_0084_executor_row_locks"
branch_labels = None
depends_on = None


# Operational activity such as credential last-use timestamps or token refresh does not change permission.
# The epoch table holds only scope keys and counters; it retains no credential or policy material.
PARTICIPANTS = {
    "lattice_memberships": ("principal", "subject", "workspace_id role active"),
    "koinon_identity_grants": ("principal", "subject", "provider_id mapping_id workspace_id role policy_revision mapping_revision active expires_at"),
    "koinon_personal_tokens": ("principal", "subject", ("purpose authorized_application_id scopes workspace_ids asset_ids resource_ids expires_at revoked_at "
        "encode(sha256(convert_to(token_hash,'UTF8')),'hex')")),
    "koinon_authorized_applications": ("principal", "subject", "client_id workspace_id scopes client_registration expires_at revoked_at"),
    "koinon_content_connections": ("principal", "owner", "provider status revision config_fingerprint external_subject external_tenant issuer scopes"),
    "koinon_conversation_shares": ("share", "id", "owner_subject review_id expires_at revoked_at"),
    "koinon_identity_providers": ("tenant", "NULL", "canonical_issuer status policy_revision"),
    "koinon_identity_mappings": ("tenant", "NULL", "provider_id group_id workspace_id role enabled revision"),
    "koinon_mcp_oauth_clients": ("tenant", "NULL", ("client_id enabled revision scopes redirect_uris "
        "encode(sha256(convert_to(client_secret_hash,'UTF8')),'hex')")),
    "koinon_organization_chat_settings": ("tenant", "NULL", "memory_policy_json revision"),
}


def _mutation_trigger(table, category, principal, fields):
    # Transition rows contain just this table; the server increments once per affected scope and statement.
    identity = "tenant_id" if table == "koinon_organization_chat_settings" else "id"
    fields = ",".join((identity, *fields.split()))
    projection = (
        f"SELECT tenant_id,coalesce({principal}::text,'') AS subject,"
        f"jsonb_build_array({fields}) AS facts FROM "
    )
    for event, sources, references in (
        ("insert", ("new_rows",), "NEW TABLE AS new_rows"),
        ("delete", ("old_rows",), "OLD TABLE AS old_rows"),
        ("update", ("old_rows", "new_rows"), "OLD TABLE AS old_rows NEW TABLE AS new_rows"),
    ):
        rows = projection + sources[0]
        if event == "update":
            other = projection + sources[1]
            rows = f"({rows} EXCEPT {other}) UNION ALL ({other} EXCEPT {rows})"
        fn = f"koinon_recorded.epoch_{table}_{event}"
        op.execute(f"""
            CREATE FUNCTION {fn}() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
            DECLARE changed record;
            BEGIN
                FOR changed IN SELECT DISTINCT tenant_id, subject,
                    koinon_recorded.authority_key(tenant_id,'{category}',subject) AS lock_id
                    FROM ({rows}) affected ORDER BY lock_id,tenant_id,subject
                LOOP
                    PERFORM pg_advisory_xact_lock(changed.lock_id);
                    INSERT INTO koinon_recorded.authority_epochs AS e(tenant,kind,subject,epoch)
                    VALUES(changed.tenant_id,'{category}',changed.subject,1)
                    ON CONFLICT(tenant,kind,subject) DO UPDATE SET epoch=e.epoch+1;
                END LOOP;
                RETURN NULL;
            END $$;
            REVOKE ALL ON FUNCTION {fn}() FROM PUBLIC;
            CREATE TRIGGER recorded_authority_{event} AFTER {event} ON public.{table}
                REFERENCING {references} FOR EACH STATEMENT EXECUTE FUNCTION {fn}();
        """)
    op.execute(f"""CREATE TRIGGER recorded_authority_truncate AFTER TRUNCATE ON public.{table}
                   FOR EACH STATEMENT EXECUTE FUNCTION koinon_recorded.authority_truncate()""")


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("""
        CREATE TABLE koinon_recorded.authority_epochs(
            tenant text NOT NULL,kind text NOT NULL,subject text NOT NULL,epoch bigint NOT NULL,
            PRIMARY KEY(tenant,kind,subject)
        );
        REVOKE ALL ON TABLE koinon_recorded.authority_epochs FROM PUBLIC;
        CREATE FUNCTION koinon_recorded.authority_key(t text,k text,s text) RETURNS bigint
            LANGUAGE sql IMMUTABLE STRICT SET search_path=pg_catalog AS $$
            SELECT hashtextextended(jsonb_build_array('koinon.recorded.authority.v1',t,k,s)::text,0)
            $$;
        REVOKE ALL ON FUNCTION koinon_recorded.authority_key(text,text,text) FROM PUBLIC;
        CREATE FUNCTION koinon_recorded.authority_truncate() RETURNS trigger
            LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            PERFORM pg_advisory_xact_lock(koinon_recorded.authority_key('','truncate',''));
            INSERT INTO koinon_recorded.authority_epochs AS e VALUES('','truncate','',1)
            ON CONFLICT(tenant,kind,subject) DO UPDATE SET epoch=e.epoch+1;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION koinon_recorded.authority_truncate() FROM PUBLIC;
        CREATE FUNCTION koinon_recorded.authority_scopes(t text,o text,r text,h text)
        RETURNS TABLE(tenant text,kind text,subject text) LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $$
            SELECT DISTINCT * FROM (VALUES ('','truncate',''),(t,'tenant',''),(t,'principal',o),
                (t,'principal',r),(t,'share',h)) AS scopes(tenant,kind,subject)
            WHERE subject IS NOT NULL
        $$;
        REVOKE ALL ON FUNCTION koinon_recorded.authority_scopes(text,text,text,text) FROM PUBLIC;
        CREATE FUNCTION public.koinon_recorded_part_authority(t text,o text,r text,h text) RETURNS bigint[]
            LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
            SELECT array_agg(coalesce(e.epoch,0) ORDER BY s.tenant,s.kind,s.subject)
            FROM koinon_recorded.authority_scopes(t,o,r,h) s
            LEFT JOIN koinon_recorded.authority_epochs e USING(tenant,kind,subject)
            WHERE current_setting('app.tenant_id',true)=t AND length(t) BETWEEN 1 AND 64
                AND length(o) BETWEEN 1 AND 512 AND length(r) BETWEEN 1 AND 512
                AND (h IS NULL OR length(h) BETWEEN 1 AND 64)
        $$;
        REVOKE ALL ON FUNCTION public.koinon_recorded_part_authority(text,text,text,text) FROM PUBLIC;
        CREATE FUNCTION public.koinon_hold_recorded_part_authority(t text,o text,r text,h text) RETURNS boolean
            LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        DECLARE lock_id bigint;
        BEGIN
            IF current_setting('transaction_isolation') <> 'read committed'
                OR current_setting('app.tenant_id',true) IS DISTINCT FROM t
                OR t IS NULL OR o IS NULL OR r IS NULL OR length(t) NOT BETWEEN 1 AND 64
                OR length(o) NOT BETWEEN 1 AND 512 OR length(r) NOT BETWEEN 1 AND 512
                OR (h IS NOT NULL AND length(h) NOT BETWEEN 1 AND 64)
                THEN RETURN false; END IF;
            FOR lock_id IN SELECT koinon_recorded.authority_key(tenant,kind,subject)
                FROM koinon_recorded.authority_scopes(t,o,r,h) ORDER BY 1
            LOOP
                IF NOT pg_try_advisory_xact_lock_shared(lock_id) THEN RETURN false; END IF;
            END LOOP;
            RETURN true;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_hold_recorded_part_authority(text,text,text,text) FROM PUBLIC;
    """)
    for table, settings in PARTICIPANTS.items():
        _mutation_trigger(table, *settings)


def downgrade():
    for table in reversed(PARTICIPANTS):
        for event in ("insert", "update", "delete", "truncate"):
            op.execute(f"DROP TRIGGER recorded_authority_{event} ON public.{table}")
            if event != "truncate":
                op.execute(f"DROP FUNCTION koinon_recorded.epoch_{table}_{event}()")
    for fn in (
        "public.koinon_hold_recorded_part_authority(text,text,text,text)",
        "public.koinon_recorded_part_authority(text,text,text,text)",
        "koinon_recorded.authority_scopes(text,text,text,text)",
        "koinon_recorded.authority_truncate()",
        "koinon_recorded.authority_key(text,text,text)",
    ):
        op.execute(f"DROP FUNCTION {fn}")
    op.execute("DROP TABLE koinon_recorded.authority_epochs")
