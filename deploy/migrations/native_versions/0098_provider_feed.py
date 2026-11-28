# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Persist scoped provider pages and pending resolutions before advancing a change cursor.

All new tables start empty. Existing deployments can keep using their prior worker.
Pause feed intake and repair forward, retaining receipts and pending resolutions.
"""

from alembic import op

revision = "koinon_0098_provider_feed"
down_revision = "koinon_0097_intake_capacity"


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        CREATE TABLE koinon_content_feed_usage (
            tenant_id varchar(64) PRIMARY KEY REFERENCES lattice_tenants(id),
            unresolved bigint NOT NULL DEFAULT 0 CHECK (unresolved >= 0),
            reserved_bytes bigint NOT NULL DEFAULT 0 CHECK (reserved_bytes >= 0)
        )
    """)
    op.execute("""
        CREATE TABLE koinon_content_feed_states (
            tenant_id varchar(64) NOT NULL, mapping_id varchar(64) NOT NULL,
            policy_id varchar(64) NOT NULL, scope_sha256 varchar(64) NOT NULL,
            epoch bigint NOT NULL CHECK (epoch>=1), cycle bigint NOT NULL CHECK (cycle>=1),
            revision bigint NOT NULL CHECK (revision>=1), sequence bigint NOT NULL CHECK (sequence>=0),
            mode varchar(16) NOT NULL CHECK (mode IN ('baseline','catchup','incremental','recovery','blocked')),
            resume_ciphertext bytea CHECK (octet_length(resume_ciphertext) BETWEEN 1 AND 1048576),
            committed_ciphertext bytea CHECK (octet_length(committed_ciphertext) BETWEEN 1 AND 1048576),
            baseline_run_id varchar(64), baseline_generation integer CHECK (baseline_generation>=1),
            CHECK ((baseline_run_id IS NULL)=(baseline_generation IS NULL)),
            FOREIGN KEY (tenant_id,mapping_id,baseline_run_id) REFERENCES koinon_content_sync_runs(tenant_id,mapping_id,id),
            terminal_page_id varchar(64), raw_count bigint NOT NULL DEFAULT 0 CHECK (raw_count>=0),
            outstanding bigint NOT NULL DEFAULT 0 CHECK (outstanding>=0),
            reserved_bytes bigint NOT NULL DEFAULT 0 CHECK (reserved_bytes>=0),
            retry_at timestamptz,
            PRIMARY KEY (tenant_id,mapping_id),
            FOREIGN KEY (tenant_id,mapping_id,policy_id) REFERENCES koinon_content_policies(tenant_id,mapping_id,id),
            CHECK (scope_sha256 ~ '^[0-9a-f]{64}$')
        )
    """)
    op.execute("""
        CREATE TABLE koinon_content_feed_pages (
            id varchar(64) PRIMARY KEY, tenant_id varchar(64) NOT NULL, mapping_id varchar(64) NOT NULL,
            policy_id varchar(64) NOT NULL, run_id varchar(64) NOT NULL,
            epoch bigint NOT NULL CHECK (epoch>=1), cycle bigint NOT NULL CHECK (cycle>=1),
            sequence bigint NOT NULL CHECK (sequence>=1), revision bigint NOT NULL CHECK (revision>=1),
            input_digest varchar(64) NOT NULL CHECK (input_digest ~ '^[0-9a-f]{64}$'),
            response_digest varchar(64) NOT NULL CHECK (response_digest ~ '^[0-9a-f]{64}$'),
            result_digest varchar(64) NOT NULL CHECK (result_digest ~ '^[0-9a-f]{64}$'),
            events_ciphertext bytea NOT NULL CHECK (octet_length(events_ciphertext) BETWEEN 1 AND 1048576),
            raw_count integer NOT NULL CHECK (raw_count BETWEEN 0 AND 200),
            terminal boolean NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id,mapping_id,epoch,cycle,sequence),
            UNIQUE (tenant_id,mapping_id,epoch,cycle,sequence,id),
            FOREIGN KEY (tenant_id,mapping_id) REFERENCES koinon_content_feed_states,
            FOREIGN KEY (tenant_id,mapping_id,policy_id) REFERENCES koinon_content_policies(tenant_id,mapping_id,id),
            FOREIGN KEY (tenant_id,mapping_id,run_id) REFERENCES koinon_content_sync_runs(tenant_id,mapping_id,id)
        )
    """)
    op.execute("""CREATE INDEX ix_feed_page_inputs ON koinon_content_feed_pages
        (tenant_id,mapping_id,epoch,cycle,input_digest)""")
    op.execute("""
        ALTER TABLE koinon_content_feed_states ADD CONSTRAINT fk_feed_terminal_page
            FOREIGN KEY (tenant_id,mapping_id,epoch,cycle,sequence,terminal_page_id)
            REFERENCES koinon_content_feed_pages(tenant_id,mapping_id,epoch,cycle,sequence,id)
    """)
    op.execute("""
        CREATE FUNCTION koinon_feed_page_immutable() RETURNS trigger
            LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            RAISE EXCEPTION 'A retained provider page is immutable' USING ERRCODE='23514';
        END $$
    """)
    op.execute("REVOKE ALL ON FUNCTION koinon_feed_page_immutable() FROM PUBLIC")
    op.execute("""
        CREATE TRIGGER immutable_feed_page BEFORE DELETE OR UPDATE OR TRUNCATE
        ON koinon_content_feed_pages FOR EACH STATEMENT EXECUTE FUNCTION koinon_feed_page_immutable()
    """)
    op.execute("""
        CREATE TABLE koinon_content_feed_resolutions (
            page_id varchar(64) NOT NULL, ordinal integer NOT NULL CHECK (ordinal BETWEEN 0 AND 199),
            tenant_id varchar(64) NOT NULL, mapping_id varchar(64) NOT NULL,
            epoch bigint NOT NULL, cycle bigint NOT NULL, sequence bigint NOT NULL,
            item_id varchar(1024) NOT NULL CHECK (length(item_id)>0),
            event_kind varchar(16) NOT NULL CHECK (event_kind IN ('upsert','deleted','removed')),
            state varchar(24) NOT NULL CHECK (state IN ('pending','included','unrelated','excluded',
                'unavailable','deleted','expansion_required','superseded')),
            object_id varchar(64), generation integer CHECK (generation>=1),
            blocks_publication boolean NOT NULL, blocks_read boolean NOT NULL,
            affects_descendants boolean NOT NULL, attempts integer NOT NULL DEFAULT 0 CHECK (attempts>=0),
            retry_at timestamptz, outcome varchar(24) CHECK (outcome IN ('included','unrelated','excluded',
                'unavailable','deleted','expansion_required')), observation_id varchar(64), work_id varchar(64),
            PRIMARY KEY (page_id,ordinal),
            UNIQUE (tenant_id,mapping_id,page_id,ordinal),
            FOREIGN KEY (tenant_id,mapping_id,epoch,cycle,sequence,page_id)
                REFERENCES koinon_content_feed_pages(tenant_id,mapping_id,epoch,cycle,sequence,id),
            FOREIGN KEY (tenant_id,mapping_id,object_id) REFERENCES koinon_content_objects(tenant_id,mapping_id,id),
            FOREIGN KEY (tenant_id,mapping_id,object_id,generation,work_id)
                REFERENCES koinon_content_sync_work(tenant_id,mapping_id,object_id,generation,id),
            FOREIGN KEY (tenant_id,mapping_id,object_id,work_id,observation_id)
                REFERENCES koinon_content_sync_observations(tenant_id,mapping_id,object_id,work_id,id),
            CHECK ((object_id IS NULL) = (generation IS NULL)),
            CHECK (observation_id IS NULL OR work_id IS NOT NULL),
            CHECK (work_id IS NULL OR object_id IS NOT NULL),
            CHECK (NOT blocks_read OR blocks_publication),
            CHECK (NOT blocks_publication OR object_id IS NOT NULL OR affects_descendants)
        )
    """)
    op.execute("""CREATE UNIQUE INDEX uq_feed_pending_item ON koinon_content_feed_resolutions
        (tenant_id,mapping_id,item_id) WHERE state='pending'""")
    op.execute("""CREATE INDEX ix_feed_pending_order ON koinon_content_feed_resolutions
        (tenant_id,mapping_id,epoch,cycle,sequence,ordinal) WHERE state='pending'""")
    op.execute("""CREATE INDEX ix_feed_open_epoch ON koinon_content_feed_resolutions
        (tenant_id,mapping_id,epoch,cycle,sequence,ordinal) WHERE state IN ('pending','expansion_required')""")
    op.execute("""CREATE INDEX ix_feed_invalidation ON koinon_content_feed_resolutions
        (tenant_id,mapping_id,object_id) WHERE state IN ('pending','expansion_required') AND blocks_publication""")
    op.execute("""CREATE INDEX ix_feed_ancestor_invalidation ON koinon_content_feed_resolutions
        (tenant_id,mapping_id,item_id) WHERE state IN ('pending','expansion_required') AND blocks_publication
        AND affects_descendants""")
    op.execute("""
        CREATE TABLE koinon_content_feed_expansions (
            tenant_id varchar(64) NOT NULL, mapping_id varchar(64) NOT NULL, page_id varchar(64) NOT NULL,
            ordinal integer NOT NULL, folder_id varchar(1024) NOT NULL, kind varchar(32) NOT NULL CHECK (kind IN
                ('refresh_descendants','recover_graph_inventory','walk_google_subtree','invalidate_descendants')), position bigint NOT NULL DEFAULT 0
                CHECK (position>=0), resume_ciphertext bytea CHECK (octet_length(resume_ciphertext) BETWEEN 1 AND 1048576),
            complete boolean NOT NULL DEFAULT false, PRIMARY KEY (page_id,ordinal),
            FOREIGN KEY (tenant_id,mapping_id,page_id,ordinal)
                REFERENCES koinon_content_feed_resolutions(tenant_id,mapping_id,page_id,ordinal)
        )
    """)
    op.execute("""CREATE INDEX ix_feed_unfinished_expansion ON koinon_content_feed_expansions
        (tenant_id,mapping_id,page_id,ordinal) WHERE NOT complete""")


def downgrade():
    raise RuntimeError(
        "Preserve provider feed receipts, checkpoints and pending work; repair forward"
    )
