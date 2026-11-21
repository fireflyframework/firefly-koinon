# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Verify a scoped connection's credential presence without exposing its envelope."""

from alembic import op

revision = "koinon_0086_credential_presence"
down_revision = "koinon_0085_recorded_authority"


def upgrade():
    op.execute("""
        CREATE FUNCTION public.koinon_source_credential_present(
            p_connection_id text, p_tenant_id text, p_owner text
        ) RETURNS boolean LANGUAGE sql STABLE STRICT SECURITY DEFINER
        SET search_path=pg_catalog AS $fn$
            SELECT EXISTS (
                SELECT 1 FROM public.koinon_content_connections AS c
                WHERE c.id=p_connection_id AND c.tenant_id=p_tenant_id AND c.owner=p_owner
                  AND c.secret_ciphertext IS NOT NULL
            )
        $fn$
    """)
    op.execute("REVOKE ALL ON FUNCTION public.koinon_source_credential_present(text,text,text) FROM PUBLIC")


def downgrade():
    raise RuntimeError("Forward only. Drain workers and revoke the credential presence function grant.")
