# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Preserve certified coverage across independently verified, disjoint publications.

The existing mutation fence stays in force while inverse indexes are built concurrently.
One short DDL transaction installs all triggers and expires previous certificates.
On lock timeout, retry the migration; invalid interrupted indexes are rebuilt.
"""

import sqlalchemy as sa
from alembic import op
from koinon.answers import disjoint_audit_sql as audit
from koinon.answers.recorded_memory_verification_sql import DEDUPLICATED_EXACT_MEMORY
from koinon.answers.release_audit_sql import PAGE as ORIGINAL_PAGE

revision = "koinon_0078_memory_audit"
down_revision = "koinon_0077b_memory_context"

OWNER = "koinon_release_proof_owner"
CHAT = (
    "threads",
    "messages",
    "runs",
    "events",
    "tool_results",
    "memory_manifests",
    "attachment_links",
)
EVIDENCE = (
    "koinon_answer_release_proofs",
    "koinon_answer_release_proof_pins",
    "koinon_answer_release_proof_sources",
    "koinon_answer_memory_attestations",
    "koinon_answer_memory_manifests",
    "koinon_answer_memory_dependencies",
    "koinon_answer_memory_pins",
    "koinon_answer_memory_turns",
    "koinon_memory_origin_attestations",
    "koinon_memory_attachment_attestations",
)
INDEXES = {
    "ix_audit_link_attachment": "koinon_chat_attachment_links (attachment_id)",
    "ix_audit_original_attachment": "koinon_memory_attachment_attestations USING gin (links jsonb_path_ops)",
    "ix_audit_run_answer_message": "koinon_chat_runs (message_id)",
    "ix_audit_run_user_message": "koinon_chat_runs (user_message_id)",
    "ix_audit_classification_run": "koinon_answer_release_projection_classifications (run_id)",
    "ix_audit_proof_generation": "koinon_answer_release_proofs (generation_id)",
    "ix_audit_answer_pin_result": "koinon_answer_release_proof_pins (result_id)",
    "ix_audit_named_generation": """koinon_chat_tool_results ((payload#>>'{release,generation_id}'))
                                    WHERE kind='answer_release'""",
    "ix_audit_named_result_pins": """koinon_chat_tool_results USING gin
        ((payload::jsonb#>'{release,result_pins}') jsonb_path_ops) WHERE kind='answer_release'""",
}


def indexes():
    with op.get_context().autocommit_block():
        op.execute("SET lock_timeout='5s'")
        try:
            for name, relation in INDEXES.items():
                invalid = op.get_bind().scalar(
                    sa.text(
                        "SELECT NOT (indisvalid AND indisready) FROM pg_catalog.pg_index "
                        "WHERE indexrelid=to_regclass(:name)"
                    ),
                    {"name": "public." + name},
                )
                if invalid:
                    op.execute(f"DROP INDEX CONCURRENTLY public.{name}")
                op.execute(
                    f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON public.{relation}"
                )
        finally:
            op.execute("RESET lock_timeout")


def private(signature, statement):
    op.execute(statement)
    op.execute(f"ALTER FUNCTION public.{signature} OWNER TO {OWNER}")
    op.execute(f"REVOKE ALL ON FUNCTION public.{signature} FROM PUBLIC")


def install_mutation_triggers(table, *, evidence, has_predecessor=True):
    original = (
        "original_attachment_integrity_revision"
        if table == "koinon_memory_attachment_attestations"
        else "integrity_revision_fence"
    )
    if has_predecessor:
        op.execute(f"DROP TRIGGER {original} ON public.{table}")
    events = "INSERT" if evidence else "INSERT OR UPDATE OR DELETE"
    conservative = "UPDATE OR DELETE OR TRUNCATE" if evidence else "TRUNCATE"
    op.execute(
        f"CREATE TRIGGER integrity_revision_fence BEFORE {conservative} ON public.{table} "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_release_integrity_mutation()"
    )
    op.execute(
        f"CREATE TRIGGER audit_lock BEFORE {events} ON public.{table} "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_audit_lock_statement()"
    )
    function = (
        "koinon_audit_evidence_insert" if evidence else "koinon_audit_chat_change"
    )
    # Alphabetical order also applies with SET CONSTRAINTS IMMEDIATE.
    op.execute(
        f"CREATE TRIGGER audit_change AFTER {events} ON public.{table} "
        f"FOR EACH ROW EXECUTE FUNCTION public.{function}()"
    )


def installed_body(signature):
    return op.get_bind().scalar(
        sa.text(
            "SELECT prosrc FROM pg_catalog.pg_proc WHERE oid=CAST(:signature AS regprocedure)"
        ),
        {"signature": "public." + signature},
    )


def install_origin_budget():
    # Both preflight and hashing must partition the same immutable 0077 material.
    original = installed_body(
        "koinon_original_origin_material(jsonb,text,boolean,text,boolean)"
    )
    inventory, separator, _ = original.partition("all_rows LIMIT 32769),")
    if not separator:
        raise RuntimeError("Expected the 0077 bounded original-origin projection")
    private(
        "koinon_audit_origin_rows(jsonb,text,boolean,text)",
        f"""
        CREATE FUNCTION public.koinon_audit_origin_rows(memories jsonb,deployment text,managed boolean,issuer text)
        RETURNS TABLE(key text,fields text[],eligible boolean)
        LANGUAGE sql STABLE SET search_path=pg_catalog SET TimeZone='UTC' AS $$
        {inventory} all_rows LIMIT 8193)
        SELECT m.key,m.fields,NOT EXISTS(SELECT FROM invalid i WHERE i.key=m.key) FROM material m
        $$""",
    )
    private("koinon_audit_origin_inputs(text[])", audit.ORIGIN_INPUTS)
    private("koinon_audit_context_budget(text[],jsonb)", audit.CONTEXT_BUDGET)
    op.execute(audit.ORIGIN_HASH)
    # Keep the 0077b admission predicates and 4 MiB return limit. The preflight runs
    # only after the exact requested tenant, owner, run and message have been matched.
    compare = installed_body("koinon_compare_release_context(jsonb)")
    old_budget = "public.koinon_release_audit_budget(keys)"
    if compare.count(old_budget) != 1:
        raise RuntimeError("Expected the 0077b recorded-context preflight")
    compare = compare.replace(
        old_budget,
        "public.koinon_audit_context_budget(keys,requests->0->'memory_environment')",
    )
    op.execute(f"""
        CREATE OR REPLACE FUNCTION public.koinon_compare_release_context(requests jsonb)
        RETURNS SETOF jsonb LANGUAGE plpgsql STABLE SECURITY DEFINER
        SET search_path=pg_catalog SET TimeZone='UTC' AS $$ {compare} $$""")


def upgrade():
    indexes()
    op.execute("SET LOCAL lock_timeout='1s'")
    op.execute("SET LOCAL statement_timeout='5s'")
    op.execute(f"CREATE SCHEMA koinon_release_audit_private AUTHORIZATION {OWNER}")
    op.execute("REVOKE ALL ON SCHEMA koinon_release_audit_private FROM PUBLIC")
    op.execute("""CREATE TABLE koinon_release_audit_private.pending_publications (
        release_id varchar(64) PRIMARY KEY, xact xid8 NOT NULL)""")
    op.execute(
        f"ALTER TABLE koinon_release_audit_private.pending_publications OWNER TO {OWNER}"
    )
    op.execute(
        "REVOKE ALL ON koinon_release_audit_private.pending_publications FROM PUBLIC"
    )
    for kind, queries in audit.REFERENCES.items():
        private(f"koinon_audit_uses_{kind}(text)", audit.reference_check(kind, queries))
    private("koinon_audit_lock_statement()", audit.LOCK)
    private("koinon_audit_advance()", audit.BUMP)
    private("koinon_audit_chat_change()", audit.CHAT)
    private("koinon_audit_evidence_insert()", audit.EVIDENCE)
    for suffix in CHAT:
        install_mutation_triggers("koinon_chat_" + suffix, evidence=False)
    for table in EVIDENCE:
        install_mutation_triggers(table, evidence=True)
    # The previous statement-level guard conservatively invalidated an empty UPDATE.
    # Preserve that administrative invalidation while indexing actual message writes.
    private(
        "koinon_audit_empty_message_update()",
        """
        CREATE FUNCTION public.koinon_audit_empty_message_update() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
        BEGIN
            IF NOT EXISTS(SELECT FROM updated_messages) THEN PERFORM public.koinon_audit_advance(); END IF;
            RETURN NULL;
        END $$""",
    )
    op.execute("""CREATE TRIGGER audit_empty_update AFTER UPDATE ON public.koinon_chat_messages
        REFERENCING NEW TABLE AS updated_messages FOR EACH STATEMENT
        EXECUTE FUNCTION public.koinon_audit_empty_message_update()""")
    install_mutation_triggers(
        "koinon_chat_attachments", evidence=False, has_predecessor=False
    )
    for table in ("koinon_content_connections", "lattice_domain_bindings"):
        op.execute(
            f"CREATE TRIGGER integrity_revision_fence BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE "
            f"ON public.{table} FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_release_integrity_mutation()"
        )
    for name in ("koinon_lock_release_proof", "koinon_lock_release_maintenance"):
        # The existing private lock routines retain their exact historical row inventory.
        # A direct maintenance classification must take the sentinel before those row locks.
        op.execute(f"ALTER FUNCTION public.{name}(text) RENAME TO {name}_rows")
        private(
            f"{name}(text)",
            f"""
            CREATE FUNCTION public.{name}(release_id text) RETURNS void
            LANGUAGE plpgsql SET search_path=pg_catalog AS $$
            BEGIN
                PERFORM public.koinon_lock_release_integrity(true);
                PERFORM public.{name}_rows(release_id);
            END $$""",
        )
    op.execute(audit.CUTOVER)
    # 0077b made compare_release_context return the exact verified Memory identity.
    # Reusing that result avoids a second identical hash pass for every audit page.
    op.execute(
        ORIGINAL_PAGE.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)
        .replace(
            "SELECT v->'header'->>'release_result_id' AS id FROM requests,",
            "SELECT v->'header'->>'release_result_id' AS id, v ? 'memory' AS verified FROM requests,",
        )
        .replace(
            "SELECT id FROM exact JOIN public.koinon_audit_exact_memory(keys) m ON m=exact.id",
            "SELECT id FROM exact WHERE verified",
        )
    )
    op.execute(audit.FINISH)
    private("koinon_audit_material_bytes(text[])", audit.MATERIAL_BYTES)
    op.execute(audit.BUDGET)
    install_origin_budget()
    op.execute(DEDUPLICATED_EXACT_MEMORY)
    op.execute(f"SET LOCAL ROLE {OWNER}")
    op.execute("SELECT public.koinon_lock_release_integrity(true)")
    op.execute("SELECT public.koinon_audit_advance()")
    op.execute("RESET ROLE")


def downgrade():
    raise RuntimeError("Retain the audit evidence and apply a forward correction")
