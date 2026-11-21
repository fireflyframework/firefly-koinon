# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Keep admission valid across continuous, identical healthy worker heartbeats.

Existing observations keep their expiry and ID. The next heartbeat uses the new
function. To restore per-heartbeat rotation, replace the function in a later revision.
"""

from alembic import op

revision = "koinon_0099_folder_heartbeat"
down_revision = "koinon_0098_provider_feed"


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.execute("SET LOCAL statement_timeout='60s'")
    op.execute("""
        CREATE OR REPLACE FUNCTION public.koinon_stamp_folder_readiness() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        DECLARE stamped_at timestamptz;
        BEGIN
            IF TG_OP='DELETE' THEN
                PERFORM pg_advisory_xact_lock(hashtextextended(OLD.instance_id::text,7521));
                RETURN OLD;
            END IF;
            IF TG_OP='UPDATE' AND NEW.instance_id <> OLD.instance_id THEN
                RAISE EXCEPTION 'Worker identity changed' USING ERRCODE='23514';
            END IF;
            PERFORM pg_advisory_xact_lock(hashtextextended(NEW.instance_id::text,7521));
            stamped_at=clock_timestamp();
            IF NEW.reason IS NULL AND NOT EXISTS (
                SELECT FROM public.koinon_folder_retention_probes p WHERE p.route_sha256=NEW.route_sha256
                AND p.reference IS NOT NULL AND p.verified_at > stamped_at-interval '90 seconds'
            ) THEN RAISE EXCEPTION 'Retained probe has no fresh read verification' USING ERRCODE='23514'; END IF;

            NEW.worker_login=current_user;
            SELECT oid INTO STRICT NEW.database_oid FROM pg_database WHERE datname=current_database();
            IF TG_OP='UPDATE' AND NEW.reason IS NULL AND OLD.expires_at > stamped_at THEN
                -- Ignore only server-issued lease fields. Compare the entire remaining
                -- record so that new readiness fields also invalidate previous IDs.
                NEW.observation_id=OLD.observation_id;
                NEW.observed_at=OLD.observed_at;
                NEW.expires_at=OLD.expires_at;
                IF NEW IS DISTINCT FROM OLD THEN NEW.observation_id=gen_random_uuid(); END IF;
            ELSE
                NEW.observation_id=gen_random_uuid();
            END IF;
            NEW.observed_at=stamped_at;
            NEW.expires_at=stamped_at+interval '90 seconds';
            RETURN NEW;
        END $$;
    """)


def downgrade():
    raise RuntimeError(
        "Correct worker readiness forward to preserve current observations"
    )
