# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Observe the scoped content epoch even when document chunks have no page numbers."""

from alembic import op

revision = "0036_adoption_document_epoch"
down_revision = "0035_recorded_part_fence"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE FUNCTION public.canon_adoption_document_epoch(t text,w text,s text)
        RETURNS jsonb LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
            SELECT jsonb_build_object('installation',store.installation,'truncations',store.truncations,'epoch',e.epoch)
              FROM public.canon_sources src
              JOIN canon_revision.document_content_epochs e ON
                  (e.tenant_id,e.workspace_id,e.source_id)=(src.tenant_id,src.workspace_id,src.id)
              CROSS JOIN canon_revision.predicate_store store
             WHERE store.singleton AND (src.tenant_id,src.workspace_id,src.id)=(t,w,s)
               AND current_setting('app.tenant_id',true)=t AND current_setting('app.workspace_id',true)=w
        $$;
        REVOKE ALL ON FUNCTION public.canon_adoption_document_epoch(text,text,text) FROM PUBLIC;
    """)


def downgrade():
    op.execute("DROP FUNCTION public.canon_adoption_document_epoch(text,text,text)")
