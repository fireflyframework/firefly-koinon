# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Retain exact authoring commands and commit scoped glossary deletions atomically.

The nullable column leaves previously recorded hashes and ancestry untouched.
Repair forward, preserving both ledgers and their shared operation identities.
"""

from alembic import op

revision = "0032_metadata_authoring_commands"
down_revision = "0031_folder_generations"


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE public.flyquery_metadata_provenance ADD COLUMN request_json jsonb")
    op.execute("""
        CREATE TABLE public.flyquery_metadata_delete_receipts (
            tenant_id text NOT NULL, workspace_id uuid NOT NULL, created_by text NOT NULL,
            producer_kind text NOT NULL CHECK (producer_kind IN ('manual','query','ingest')),
            producer_operation_id uuid NOT NULL, entity_kind text NOT NULL CHECK (entity_kind='glossary'),
            entity_id uuid NOT NULL,
            prior_provenance_id uuid NOT NULL UNIQUE REFERENCES public.flyquery_metadata_provenance(id),
            issued_in xid8 NOT NULL DEFAULT pg_current_xact_id(),
            request_json jsonb NOT NULL, request_sha256 varchar(64) NOT NULL,
            PRIMARY KEY (tenant_id,workspace_id,created_by,producer_kind,producer_operation_id)
        );
        ALTER TABLE public.flyquery_metadata_delete_receipts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE public.flyquery_metadata_delete_receipts FORCE ROW LEVEL SECURITY;
        CREATE POLICY scoped_metadata_delete ON public.flyquery_metadata_delete_receipts
            USING (tenant_id=current_setting('app.tenant_id',true)
                   AND workspace_id::text=current_setting('app.workspace_id',true));
        REVOKE ALL ON public.flyquery_metadata_delete_receipts FROM PUBLIC;
        CREATE TRIGGER retain_delete_receipt BEFORE UPDATE OR DELETE
            ON public.flyquery_metadata_delete_receipts
            FOR EACH ROW EXECUTE FUNCTION public.koinon_metadata_manifest_guard();
        CREATE TRIGGER retain_delete_receipts BEFORE TRUNCATE ON public.flyquery_metadata_delete_receipts
            EXECUTE FUNCTION public.koinon_metadata_manifest_guard();
    """)
    _operation_identity()
    _request_guard()
    _delete()


def _operation_identity():
    # Two independent uniqueness constraints would both admit a concurrent create and delete.
    # One additional narrow index arbitrates both operations, even at snapshot isolation.
    op.execute("""
        CREATE TABLE structured_revision.metadata_operation_keys (
            tenant_id text NOT NULL, workspace_id uuid NOT NULL, created_by text NOT NULL,
            producer_kind text NOT NULL, producer_operation_id uuid NOT NULL,
            PRIMARY KEY (tenant_id,workspace_id,created_by,producer_kind,producer_operation_id)
        );
        REVOKE ALL ON structured_revision.metadata_operation_keys FROM PUBLIC;
        CREATE FUNCTION structured_revision.reserve_metadata_operation() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            INSERT INTO structured_revision.metadata_operation_keys VALUES
                (NEW.tenant_id,NEW.workspace_id,NEW.created_by,NEW.producer_kind,NEW.producer_operation_id);
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION structured_revision.reserve_metadata_operation() FROM PUBLIC;
        CREATE TRIGGER reserve_metadata_operation AFTER INSERT ON public.flyquery_metadata_provenance
            FOR EACH ROW WHEN (NEW.producer_ordinal=0)
            EXECUTE FUNCTION structured_revision.reserve_metadata_operation();
        CREATE TRIGGER reserve_metadata_operation AFTER INSERT ON public.flyquery_metadata_delete_receipts
            FOR EACH ROW EXECUTE FUNCTION structured_revision.reserve_metadata_operation();
    """)


def _request_guard():
    op.execute("""
        CREATE FUNCTION public.koinon_metadata_request_guard() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        DECLARE
            request jsonb := NEW.request_json;
            deletion boolean := TG_TABLE_NAME='flyquery_metadata_delete_receipts';
            ordinal integer := 0;
            size integer := 1;
            member jsonb;
            ancestry public.flyquery_metadata_provenance;
        BEGIN
            IF NOT deletion THEN
                IF request IS NULL THEN RETURN NEW; END IF;
                ordinal := NEW.producer_ordinal;
                size := NEW.producer_size;
                IF request->'manifest' IS DISTINCT FROM NEW.manifest_json THEN
                    RAISE EXCEPTION 'Authoring manifest mismatch' USING ERRCODE='23514';
                END IF;
            END IF;
            IF NOT coalesce(
                jsonb_typeof(request)='object' AND octet_length(request::text)<=2097152
                AND request - ARRAY['schema','tenant','workspace','actor','producer','operation',
                                    'members','manifest']
                    = '{}'::jsonb
                AND request->'schema' = '"koinon.structured-metadata-request.v1"'
                AND request->'tenant'=to_jsonb(NEW.tenant_id) AND NEW.tenant_id<>''
                AND request->'workspace'=to_jsonb(NEW.workspace_id)
                AND request->'actor'=to_jsonb(NEW.created_by) AND NEW.created_by<>''
                AND request->'producer'=to_jsonb(NEW.producer_kind)
                AND request->'operation'=to_jsonb(NEW.producer_operation_id)
                AND jsonb_typeof(request->'manifest')='object'
                AND jsonb_typeof(request->'members')='array'
                AND NEW.request_sha256=public.koinon_json_sha256(request), false)
            THEN RAISE EXCEPTION 'Invalid normalized authoring command' USING ERRCODE='23514'; END IF;
            member := request->'members'->ordinal;
            IF NOT coalesce(jsonb_array_length(request->'members')=size AND size BETWEEN 1 AND 500
                AND jsonb_typeof(member)='object'
                AND member ?& ARRAY['kind','action','target','prior_provenance','prior_revision','changes']
                AND member - ARRAY['kind','action','target','prior_provenance',
                                    'prior_revision','changes']='{}'::jsonb
                AND member->'kind'=to_jsonb(NEW.entity_kind) AND jsonb_typeof(member->'changes')='object'
                AND ((deletion AND member->>'action'='delete' AND member->'changes'='{}'::jsonb)
                    OR (NOT deletion AND member->>'action' IN ('create','update'))), false)
            THEN RAISE EXCEPTION 'Invalid authoring group member' USING ERRCODE='23514'; END IF;
            IF member->>'action'='create' THEN
                IF (member->'target',member->'prior_provenance',member->'prior_revision')
                    IS DISTINCT FROM ('null'::jsonb,'null'::jsonb,'null'::jsonb)
                THEN RAISE EXCEPTION 'Create cannot carry a predecessor' USING ERRCODE='23514'; END IF;
            ELSE
                IF member->'target' IS DISTINCT FROM to_jsonb(NEW.entity_id)
                    OR jsonb_typeof(member->'prior_revision') IS DISTINCT FROM 'string'
                    OR length(member->>'prior_revision') NOT BETWEEN 1 AND 128
                THEN RAISE EXCEPTION 'Invalid authoring precondition' USING ERRCODE='23514'; END IF;
                SELECT * INTO ancestry FROM public.flyquery_metadata_provenance
                    WHERE id=(member->>'prior_provenance')::uuid AND tenant_id=NEW.tenant_id
                    AND workspace_id=NEW.workspace_id AND entity_id=NEW.entity_id
                    AND entity_kind=NEW.entity_kind;
                IF ancestry.id IS NULL OR member->'prior_provenance' IS DISTINCT FROM to_jsonb(ancestry.id)
                    OR NOT (request->'manifest' @> ancestry.manifest_json)
                    OR NOT (request->'manifest'->'provenance_ids' @> jsonb_build_array(ancestry.id))
                THEN RAISE EXCEPTION 'Authoring predecessor mismatch' USING ERRCODE='23514'; END IF;
                IF deletion THEN
                    IF NEW.issued_in<>pg_current_xact_id() OR NEW.prior_provenance_id<>ancestry.id
                        OR request->'manifest' IS DISTINCT FROM
                        jsonb_set(ancestry.manifest_json,'{provenance_ids}',(
                            SELECT jsonb_agg(value ORDER BY value COLLATE "C") FROM jsonb_array_elements_text(
                                ancestry.manifest_json->'provenance_ids' || jsonb_build_array(ancestry.id))))
                    THEN RAISE EXCEPTION 'Deletion requires exact ancestry' USING ERRCODE='23514'; END IF;
                END IF;
            END IF;
            RETURN NEW;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_metadata_request_guard() FROM PUBLIC;
        CREATE TRIGGER check_authoring_request BEFORE INSERT ON public.flyquery_metadata_provenance
            FOR EACH ROW EXECUTE FUNCTION public.koinon_metadata_request_guard();
        CREATE FUNCTION public.koinon_metadata_request_group_guard() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            -- Each non-null member already matched its own ordinal and its hash. The older
            -- group guard checks equal hashes. Do not allow a legacy member to stand for a
            -- member of a normalized command merely by copying that hash.
            IF EXISTS (SELECT FROM public.flyquery_metadata_provenance WHERE tenant_id=NEW.tenant_id
                AND workspace_id=NEW.workspace_id AND created_by=NEW.created_by
                AND producer_kind=NEW.producer_kind AND producer_operation_id=NEW.producer_operation_id
                AND (request_json IS NULL) <> (NEW.request_json IS NULL))
            THEN RAISE EXCEPTION 'Mixed authoring request formats' USING ERRCODE='23514'; END IF;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_metadata_request_group_guard() FROM PUBLIC;
        CREATE CONSTRAINT TRIGGER check_authoring_group AFTER INSERT ON public.flyquery_metadata_provenance
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (NEW.producer_ordinal=0 AND NEW.producer_size>1)
            EXECUTE FUNCTION public.koinon_metadata_request_group_guard();
        CREATE TRIGGER check_authoring_request BEFORE INSERT ON public.flyquery_metadata_delete_receipts
            FOR EACH ROW EXECUTE FUNCTION public.koinon_metadata_request_guard();
    """)


def _delete():
    op.execute("""
        CREATE FUNCTION public.koinon_require_metadata_delete_receipt() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            IF EXISTS (SELECT FROM public.flyquery_metadata_provenance WHERE id=OLD.source_provenance_id
                       AND request_json IS NULL AND tenant_id=OLD.tenant_id AND workspace_id=OLD.workspace_id)
            THEN RETURN OLD; END IF;
            IF NOT EXISTS (SELECT FROM public.flyquery_metadata_delete_receipts
                    WHERE prior_provenance_id=OLD.source_provenance_id AND tenant_id=OLD.tenant_id
                    AND workspace_id=OLD.workspace_id AND entity_id=OLD.id AND issued_in=pg_current_xact_id())
            THEN RAISE EXCEPTION 'Deletion requires a current receipt' USING ERRCODE='23514'; END IF;
            RETURN OLD;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_require_metadata_delete_receipt() FROM PUBLIC;
        CREATE TRIGGER require_authoring_delete_receipt BEFORE DELETE ON public.flyquery_glossary_terms
            FOR EACH ROW WHEN (OLD.source_provenance_id IS NOT NULL)
            EXECUTE FUNCTION public.koinon_require_metadata_delete_receipt();

        CREATE FUNCTION public.koinon_apply_metadata_delete() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $$
        BEGIN
            -- Pre-migration operations have no reservation in the new key index.
            IF EXISTS (SELECT FROM public.flyquery_metadata_provenance WHERE tenant_id=NEW.tenant_id
                AND workspace_id=NEW.workspace_id AND created_by=NEW.created_by
                AND producer_kind=NEW.producer_kind AND producer_operation_id=NEW.producer_operation_id)
            THEN RAISE EXCEPTION 'Authoring operation already used' USING ERRCODE='23505'; END IF;
            DELETE FROM public.flyquery_glossary_terms t USING public.flyquery_metadata_provenance p
                WHERE t.id=NEW.entity_id AND t.tenant_id=NEW.tenant_id AND t.workspace_id=NEW.workspace_id
                AND t.source_provenance_id=NEW.prior_provenance_id AND p.id=t.source_provenance_id
                AND t.updated_at=(NEW.request_json->'members'->0->>'prior_revision')::timestamptz
                AND p.payload_json=public.koinon_metadata_payload('glossary',to_jsonb(t));
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Metadata delete precondition failed' USING ERRCODE='23514';
            END IF;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_apply_metadata_delete() FROM PUBLIC;
        CREATE TRIGGER apply_metadata_delete AFTER INSERT ON public.flyquery_metadata_delete_receipts
            FOR EACH ROW EXECUTE FUNCTION public.koinon_apply_metadata_delete();

        CREATE FUNCTION public.koinon_delete_metadata(request jsonb) RETURNS uuid
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $$
        DECLARE
            m jsonb := request->'members'->0;
            stored public.flyquery_metadata_delete_receipts;
        BEGIN
            IF request->>'tenant' IS DISTINCT FROM current_setting('app.tenant_id',true)
                OR request->>'workspace' IS DISTINCT FROM current_setting('app.workspace_id',true)
            THEN RAISE EXCEPTION 'Metadata operation outside transaction scope' USING ERRCODE='42501'; END IF;
            INSERT INTO public.flyquery_metadata_delete_receipts
                (tenant_id,workspace_id,created_by,producer_kind,producer_operation_id,
                 entity_kind,entity_id,prior_provenance_id,request_json,request_sha256)
                VALUES(request->>'tenant',(request->>'workspace')::uuid,request->>'actor',request->>'producer',
                       (request->>'operation')::uuid,m->>'kind',(m->>'target')::uuid,
                       (m->>'prior_provenance')::uuid,request,public.koinon_json_sha256(request))
                ON CONFLICT (tenant_id,workspace_id,created_by,producer_kind,producer_operation_id)
                DO NOTHING RETURNING * INTO stored;
            IF NOT FOUND THEN
                SELECT * INTO stored FROM public.flyquery_metadata_delete_receipts
                    WHERE tenant_id=request->>'tenant'
                    AND workspace_id=(request->>'workspace')::uuid AND created_by=request->>'actor'
                    AND producer_kind=request->>'producer'
                    AND producer_operation_id=(request->>'operation')::uuid;
                IF stored.request_json IS DISTINCT FROM request THEN
                    RAISE EXCEPTION 'Authoring operation changed' USING ERRCODE='23505';
                END IF;
            END IF;
            RETURN stored.entity_id;
        END $$;
        REVOKE ALL ON FUNCTION public.koinon_delete_metadata(jsonb) FROM PUBLIC;
    """)


def downgrade():
    raise RuntimeError("Preserve the immutable command and deletion ledgers; repair forward.")
