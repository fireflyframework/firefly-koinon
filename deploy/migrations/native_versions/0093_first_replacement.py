# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Bind a changed first scan to the original verified during the paused upgrade."""

import sqlalchemy as sa
from alembic import op

revision = "koinon_0093_first_replacement"
down_revision = "koinon_0092_workbook_placement"


def upgrade():
    db = op.get_bind()
    db.exec_driver_sql("SET LOCAL lock_timeout='5s'")
    signature = "koinon_adoption.capture_predecessor(public.koinon_content_imports)"
    definition = db.scalar(
        sa.text("SELECT pg_get_functiondef(to_regprocedure(:name))"),
        {"name": signature},
    )
    marker = "RETURN FOUND;"
    if not definition or definition.count(marker) != 1:
        raise RuntimeError(
            "Expected the existing adopted predecessor reservation function"
        )

    # Old rows already have a non-null adoption ID and digest. The new constraint
    # protects new reservations without scanning the immutable history under a DDL lock.
    op.execute("""
        ALTER TABLE koinon_adoption.replacement_predecessors
          ADD COLUMN upgrade_verification_id varchar(64),
          ADD CONSTRAINT fk_replacement_upgrade_verification FOREIGN KEY (upgrade_verification_id)
            REFERENCES koinon_adoption.verifications(id) NOT VALID,
          ALTER COLUMN adoption_id DROP NOT NULL,
          ALTER COLUMN adoption_sha256 DROP NOT NULL,
          ADD CONSTRAINT ck_replacement_predecessor_origin CHECK (
            (adoption_id IS NOT NULL AND adoption_sha256 IS NOT NULL AND upgrade_verification_id IS NULL) OR
            (adoption_id IS NULL AND adoption_sha256 IS NULL AND upgrade_verification_id IS NOT NULL)
          ) NOT VALID
    """)
    # Keep the established active-adoption path and the original function's owner/ACL.
    # A first replacement requires both the historical configuration proof and
    # the authorized publisher's fresh, single-use reservation in this transaction.
    fallback = """
          IF FOUND THEN RETURN true; END IF;
          INSERT INTO koinon_adoption.replacement_predecessors
            (attempt_id,prior_attempt_id,structure_id,effective_revision,verification_id,
             work_id,observation_id,upgrade_verification_id)
          SELECT p.id,live.attempt_id,live.producer->>'structure_publication_id',live.effective_revision,
                 live.id,w.id,obs.id,archived.id
            FROM koinon_adoption.verifications live
            JOIN koinon_adoption.consumptions effect ON effect.witness=live.id
            JOIN koinon_adoption.upgrades u ON (u.tenant_id,u.mapping_id)=(live.tenant_id,live.mapping_id)
            JOIN koinon_adoption.verifications archived
              ON (archived.transaction_id,archived.tenant_id,archived.mapping_id,archived.object_id)=
                 (u.transaction_id,u.tenant_id,u.mapping_id,live.object_id)
             AND archived.run_id IS NULL AND archived.verification_sha256=live.verification_sha256
             AND archived.producer=live.producer
            JOIN public.koinon_content_objects o ON o.id=live.object_id
            JOIN public.koinon_content_sync_work w ON w.id=effect.candidate->>'work_id'
            JOIN public.koinon_content_file_processing_resolutions route ON route.id=w.processing_resolution_id
            JOIN public.koinon_content_sync_observations obs ON obs.id=effect.candidate->>'observation_id'
           WHERE live.transaction_id=pg_current_xact_id() AND live.run_id IS NOT NULL
             AND (live.tenant_id,live.mapping_id,live.object_id)=(p.tenant_id,p.mapping_id,p.object_id)
             AND (o.tenant_id,o.mapping_id,o.generation,o.mapping_revision,o.remote_version,o.remote_kind)=
                 (p.tenant_id,p.mapping_id,p.generation,p.mapping_revision,p.remote_version,'file')
             AND (live.native_version_id,live.sha256,live.effective_revision)=
                 (o.published_native_version_id,o.published_sha256,o.published_local_revision)
             AND (w.tenant_id,w.mapping_id,w.object_id,w.generation,w.remote_version,w.status,
                  w.expected_local_revision,w.expected_sha256,w.processing_resolution_id)=
                 (p.tenant_id,p.mapping_id,p.object_id,p.generation,p.remote_version,'admitted',
                  live.effective_revision,live.sha256,p.processing_resolution_id)
             AND w.attempt_id IS NULL
             AND (obs.run_id,obs.work_id,obs.object_id,obs.generation,obs.remote_version)=
                 (live.run_id,w.id,p.object_id,p.generation,p.remote_version)
             AND NOT EXISTS (SELECT FROM public.koinon_content_sync_observations newer
                 WHERE newer.work_id=w.id AND newer.run_id=live.run_id AND
                   (newer.page_sequence,newer.item_sequence)>(obs.page_sequence,obs.item_sequence))
             AND (effect.candidate->>'action',effect.candidate->>'policy_id',effect.candidate->>'resolution_id',
                  effect.candidate->>'remote_version',effect.remote_sha,effect.remote_size)=
                 ('replace',u.policy_id,route.id,p.remote_version,p.sha256,p.size_bytes)
             AND effect.expires_at>clock_timestamp()
             AND (route.policy_id,route.policy_revision,route.resolved_mode)=
                 (u.policy_id,p.mapping_revision,CASE live.native_domain
                    WHEN 'canon' THEN 'document' WHEN 'structured' THEN 'dataset' END)
             AND (p.source_id,p.asset_id)=(live.producer->>'source_id',live.producer->>'asset_id')
             AND NOT EXISTS (SELECT FROM koinon_adoption.publications adopted
                 WHERE (adopted.tenant_id,adopted.mapping_id,adopted.object_id)=
                       (p.tenant_id,p.mapping_id,p.object_id))
             AND public.koinon_structure_authority(live.run_id,live.worker_id,live.job_attempt)->>'policy_id'=u.policy_id;
          RETURN FOUND;
    """
    db.exec_driver_sql(
        definition.replace(marker, fallback), execution_options={"no_parameters": True}
    )


def downgrade():
    raise RuntimeError(
        "Repair forward to retain verified first-replacement predecessors"
    )
