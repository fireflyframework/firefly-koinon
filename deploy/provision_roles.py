# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Provision separate configured roles; never invent or print a deployment credential."""

import argparse
import ipaddress
import json
import os
from urllib.parse import urlsplit

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

ROLES = (
    ("KOINON_DATABASE_URL", False, ("lattice_", "koinon_", "pyfly_", "firefly_")),
    ("KOINON_CANON_DATABASE_URL", False, ("canon_",)),
    ("KOINON_CANON_ADMIN_DATABASE_URL", True, ("canon_",)),
    ("KOINON_STRUCTURED_DATABASE_URL", False, ("flyquery_",)),
    ("KOINON_STRUCTURED_ADMIN_DATABASE_URL", True, ("flyquery_",)),
)


EMAIL_RECOVERY_TABLES = (
    "koinon_welcome_recoveries",
    "koinon_email_provider_bindings",
    "koinon_email_operation_inspections",
    "koinon_email_operation_observations",
)


_ADOPTION_READER = "public.koinon_adoption_producer(text,text,text,text)"


def _grant_adoption_reader(connection, role, *, check=False):
    """Older structural installations have no adoption resolver to provision."""
    if not connection.execute("SELECT to_regprocedure(%s)", (_ADOPTION_READER,)).fetchone()[0]:
        return
    if not check:
        connection.execute(
            sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM PUBLIC").format(sql.SQL(_ADOPTION_READER))
        )
        connection.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                sql.SQL(_ADOPTION_READER), sql.Identifier(role)
            )
        )
    public, reader = connection.execute(
        "SELECT has_function_privilege('public', %s, 'EXECUTE'), "
        "has_function_privilege(%s, %s, 'EXECUTE')",
        (_ADOPTION_READER, role, _ADOPTION_READER),
    ).fetchone()
    if public or not reader:
        raise ValueError("Adoption resolver requires an explicit reader grant and no PUBLIC execution")


_ADOPTION_API = (
    "koinon_adoption.begin_paused(text,text,text,uuid,uuid,text,text,jsonb,integer)",
    "koinon_adoption.consume_paused(uuid,text,text,text,uuid,uuid,text,text,jsonb)",
    "koinon_adoption.population(text,text,text,jsonb,integer)",
    "koinon_adoption.authorize_upgrade(text,text,text,text,integer)",
)


_VERIFIER_FUNCTIONS = (
    "koinon_adoption.paused_candidate(uuid,text)",
    "koinon_adoption.paused_workbook(uuid,text)",
    "koinon_adoption.finish_paused(uuid,text,jsonb,jsonb,text,text,text,bigint)",
    "koinon_adoption.workbook_manifest(text,text,text,text,text,integer)",
    "koinon_adoption.verifier_candidate(text,text,text,text,text,integer)",
    "koinon_adoption.finish_verification(text,text,text,text,text,integer,jsonb,jsonb,text,text,text,bigint)",
)


_OBSERVER_FUNCTIONS = (
    "koinon_adoption.provider_observation(text,text,text,text,text,integer)",
    "koinon_adoption.paused_observation(uuid,text)",
)


_OPERATION_API = (
    "koinon_adoption.start_operation(text,text,text,uuid,uuid,text,jsonb,integer,integer)",
    "koinon_adoption.replay_operation(text,text,text,uuid,text,uuid,integer,jsonb)",
    "koinon_adoption.operation_status(text,text,text,uuid,text)",
    "koinon_adoption.operation_items_page(text,text,text,uuid,text,text,integer)",
    "koinon_adoption.cancel_operation(text,text,text,uuid,text)",
    "koinon_adoption.renew_operation(uuid,text,text,text,uuid,text,jsonb)",
    "koinon_adoption.consume_operation(uuid,text,text,text,uuid,text,jsonb,text)",
)
_OPERATION_WORKER = (
    "koinon_adoption.next_operation()",
    "koinon_adoption.enumerate_operation(uuid,integer)",
    "koinon_adoption.claim_operation(uuid)",
    "koinon_adoption.fail_operation_item(uuid,text,bigint,text)",
)
_OPERATION_VERIFIER = (
    "koinon_adoption.operation_candidate(uuid,text,bigint)",
    "koinon_adoption.operation_workbook(uuid,text,bigint)",
    "koinon_adoption.finish_operation_item(uuid,text,bigint,jsonb,jsonb,text,text,text,bigint,timestamptz)",
)
_OPERATION_OBSERVER = ("koinon_adoption.operation_observation(uuid,text,bigint)",)


def _installed_operation_functions(connection, signatures):
    installed = connection.execute("SELECT to_regclass('koinon_adoption.operations')").fetchone()[0]
    return signatures if installed else ()


_VERIFIER_CONSUMER = (
    "public.koinon_consume_folder_verification(text,text,text,text,text,integer,text,text,bigint)"
)


def provision_folder_identity_policy(connection, *, disabled, check):
    """Pin the same canonical issuer used by the API for corporate workspace grants."""
    issuer = None if disabled else os.environ.get("KOINON_OIDC_ISSUER")
    if issuer is not None:
        parsed = urlsplit(issuer)
        host = parsed.hostname
        try:
            loopback = ipaddress.ip_address(host).is_loopback if host else False
        except ValueError:
            loopback = host == "localhost"
        if (
            not host or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or "|" in issuer or len(issuer) > 2048
            or any(ch.isspace() or not ch.isprintable() for ch in issuer)
            or not (parsed.scheme == "https" or (loopback and parsed.scheme == "http"))
        ):
            raise ValueError("Configure a canonical OIDC issuer URL for folder verification")
        _ = parsed.port

    policy = "koinon_adoption.identity_policy"
    private = connection.execute(
        "SELECT c.relowner=n.nspowner AND NOT EXISTS ("
        "SELECT FROM (SELECT c.relacl AS acl UNION ALL SELECT a.attacl FROM pg_attribute a "
        "WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped) acl "
        "CROSS JOIN LATERAL aclexplode(acl.acl) grant_entry WHERE grant_entry.grantee<>c.relowner) "
        "FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.oid=to_regclass(%s)",
        (policy,),
    ).fetchone()
    if private != (True,):
        raise RuntimeError("Folder corporate issuer policy requires a private owner-only table")
    if not check and (disabled or issuer is not None):
        connection.execute(
            "UPDATE koinon_adoption.identity_policy SET canonical_issuer=%s WHERE singleton "
            "AND canonical_issuer IS DISTINCT FROM %s", (issuer, issuer),
        )
    row = connection.execute(
        "SELECT canonical_issuer FROM koinon_adoption.identity_policy WHERE singleton"
    ).fetchone()
    if row is None or ((disabled or issuer is not None) and row != (issuer,)):
        raise RuntimeError("Folder corporate issuer policy differs from the deployment configuration")


def grant_folder_verifier_consumer(connection, publisher, *, check=False):
    """Only the configured publishing supervisor may consume a prepared verification."""
    if not publisher:
        raise ValueError("Folder verification requires the publishing supervisor role")
    if not check:
        connection.execute(
            sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                sql.SQL(_VERIFIER_CONSUMER), sql.Identifier(publisher)
            )
        )
    valid = connection.execute(
        "SELECT has_function_privilege(%s,p.oid,'EXECUTE') AND "
        "NOT EXISTS (SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) g "
        "WHERE g.grantee<>p.proowner AND (g.grantee<>to_regrole(quote_ident(%s)) OR g.is_grantable)) "
        "FROM pg_proc p WHERE p.oid=%s::regprocedure",
        (publisher, publisher, _VERIFIER_CONSUMER),
    ).fetchone()[0]
    if not valid:
        raise RuntimeError("Only the configured publishing supervisor may consume folder verification")


def _check_isolated_verifier_login(connection, role):
    identity = connection.execute(
        "SELECT rolcanlogin AND NOT (rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls OR "
        "rolreplication OR rolinherit) AND NOT EXISTS (SELECT FROM pg_auth_members "
        "WHERE roleid=r.oid OR member=r.oid) AND NOT EXISTS (SELECT FROM pg_shdepend "
        "WHERE refclassid='pg_authid'::regclass AND refobjid=r.oid AND deptype='o' AND "
        "dbid IN (0,(SELECT oid FROM pg_database WHERE datname=current_database()))) "
        "AND NOT has_database_privilege(r.oid,current_database(),'CREATE') "
        "AND NOT EXISTS (SELECT FROM pg_namespace n WHERE n.nspname !~ '^pg_' AND "
        "n.nspname<>'information_schema' AND has_schema_privilege(r.oid,n.oid,'CREATE')) "
        "FROM pg_roles r WHERE rolname=%s",
        (role,),
    ).fetchone()
    if identity != (True,):
        raise RuntimeError(
            "Folder verifier requires a dedicated non-owner LOGIN NOINHERIT without memberships"
        )


def grant_folder_verifier(connection, role, *, check=False):
    """Expose the fenced verification interface. Raw evidence stays under the schema owner."""
    signatures = _VERIFIER_FUNCTIONS + _installed_operation_functions(connection, _OPERATION_VERIFIER)
    _grant_verification_interface(connection, role, signatures, check=check)


def grant_provider_observation(connection, role, *, check=False):
    """The observer may fetch a credential only for a live fenced verification."""
    signatures = _OBSERVER_FUNCTIONS + _installed_operation_functions(connection, _OPERATION_OBSERVER)
    _grant_verification_interface(connection, role, signatures, check=check)


def _grant_verification_interface(connection, role, signatures, *, check):
    _check_isolated_verifier_login(connection, role)
    target = sql.Identifier(role)
    if not check:
        connection.execute(sql.SQL("GRANT USAGE ON SCHEMA koinon_adoption TO {}").format(target))
        for signature in signatures:
            connection.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(sql.SQL(signature), target)
            )

    if connection.execute(
        "SELECT NOT has_schema_privilege(%s,'koinon_adoption','USAGE') "
        "OR has_schema_privilege(%s,'koinon_adoption','USAGE WITH GRANT OPTION') "
        "OR has_schema_privilege('public','koinon_adoption','USAGE')",
        (role, role),
    ).fetchone()[0]:
        raise RuntimeError("Folder verifier requires private, nondelegable schema usage")

    drift = connection.execute(
        "SELECT EXISTS (SELECT FROM pg_class c CROSS JOIN LATERAL ("
        " SELECT c.relacl AS acl UNION ALL SELECT a.attacl FROM pg_attribute a "
        " WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped) e "
        " CROSS JOIN LATERAL aclexplode(e.acl) g WHERE c.relnamespace='koinon_adoption'::regnamespace "
        "AND c.relkind IN ('r','p') AND g.grantee<>c.relowner)"
    ).fetchone()[0]
    if drift:
        raise RuntimeError("Unexpected private verification table privilege")

    allowed_interfaces = (
        *_ADOPTION_API, *_VERIFIER_FUNCTIONS, *_OBSERVER_FUNCTIONS,
        *_OPERATION_API, *_OPERATION_WORKER, *_OPERATION_VERIFIER, *_OPERATION_OBSERVER,
    )
    unexpected_function = connection.execute(
        "WITH expected AS (SELECT to_regprocedure(s) AS oid FROM unnest(%s::text[]) s), "
        "interfaces AS (SELECT to_regprocedure(s) AS oid FROM unnest(%s::text[]) s), "
        "target AS (SELECT to_regrole(quote_ident(%s)) AS oid) "
        "SELECT EXISTS (SELECT FROM pg_proc p CROSS JOIN target t CROSS JOIN LATERAL aclexplode("
        "coalesce(p.proacl,acldefault('f',p.proowner))) g WHERE g.grantee<>p.proowner AND ("
        "(EXISTS (SELECT FROM expected e WHERE e.oid=p.oid) AND (g.grantee<>t.oid OR g.is_grantable)) OR "
        "(g.grantee=t.oid AND NOT EXISTS (SELECT FROM expected e WHERE e.oid=p.oid)) OR "
        "(p.pronamespace='koinon_adoption'::regnamespace AND NOT EXISTS "
        "(SELECT FROM interfaces i WHERE i.oid=p.oid)))) OR EXISTS (SELECT FROM pg_proc p CROSS JOIN target t "
        "WHERE p.pronamespace='koinon_adoption'::regnamespace AND "
        "has_function_privilege(t.oid,p.oid,'EXECUTE') <> EXISTS (SELECT FROM expected e WHERE e.oid=p.oid))",
        (list(signatures), list(allowed_interfaces), role),
    ).fetchone()[0]
    if unexpected_function:
        raise RuntimeError("Unexpected folder verification function privilege")
    excess = connection.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE "
        "(n.nspname ~ '^(koinon|lattice|pyfly|firefly|canon|flyquery|structured)(_|$)' OR "
        "(n.nspname='public' AND c.relname ~ '^(koinon|lattice|pyfly|firefly|canon|flyquery)_')) "
        "AND c.relkind IN ('r','p','v','m','f') AND "
        "(has_table_privilege(%s,c.oid,'DELETE,TRUNCATE,TRIGGER,MAINTAIN') OR "
        "has_any_column_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,REFERENCES')) LIMIT 1",
        (role, role),
    ).fetchone()
    if excess:
        raise RuntimeError(f"Folder verifier has unexpected access to {excess[0]}")
    if connection.execute(
        "SELECT EXISTS (SELECT FROM pg_namespace WHERE nspname='structured_revision' "
        "AND has_schema_privilege(%s,oid,'USAGE,CREATE'))",
        (role,),
    ).fetchone()[0]:
        raise RuntimeError("Folder verifier must not access the private Structured revision schema")


_VERIFIER_CANON_COLUMNS = {
    "canon_sources": "id tenant_id workspace_id status n_chunks",
    "canon_chunks": "id tenant_id workspace_id source_id index_in_source total_chunks content "
    "char_start char_end page section_path",
    "canon_source_heads": "tenant_id workspace_id source_id version_id extraction_id",
    "canon_source_versions": "id tenant_id workspace_id source_id filename source_publication_json artifact_id",
    "canon_source_artifacts": "id sha256 bytes role",
    "canon_source_extractions": "id tenant_id workspace_id source_id version_id implementation "
    "normalized_artifact_id projection purpose coverage",
    "canon_source_transform_steps": "tenant_id workspace_id source_id extraction_id ordinal stage "
    "implementation parameters input_artifact_id output_artifact_id",
    "canon_source_parts": "tenant_id workspace_id source_id id extraction_id artifact_id kind ordinal sha256 "
    "text section_path page parent_id char_start char_end projection_chunk_id",
}
_VERIFIER_CANON_FUNCTIONS = (
    "public.canon_lock_recorded_part(text,text,text,uuid,bigint,bigint)",
    "public.canon_adoption_document_epoch(text,text,text)",
)


def grant_folder_verifier_canon(connection, role, *, check=False):
    """Read the native manifest with tenant/workspace policies and the captured content epoch."""
    _check_isolated_verifier_login(connection, role)
    target = sql.Identifier(role)
    for table, fields in _VERIFIER_CANON_COLUMNS.items():
        columns = fields.split()
        qualified = "public." + table
        if not check:
            connection.execute(
                sql.SQL("GRANT SELECT ({}) ON {} TO {}").format(
                    sql.SQL(", ").join(map(sql.Identifier, columns)), sql.Identifier("public", table), target
                )
            )
        read, policy_active, whole_table = connection.execute(
            "SELECT ARRAY(SELECT a.attname FROM pg_attribute a WHERE a.attrelid=c.oid "
            "AND a.attnum>0 AND NOT a.attisdropped AND has_column_privilege(%s,c.oid,a.attnum,'SELECT')), "
            "c.relrowsecurity AND c.relforcerowsecurity, has_table_privilege(%s,c.oid,'SELECT') "
            "FROM pg_class c WHERE c.oid=%s::regclass",
            (role, role, qualified),
        ).fetchone()
        if set(read) != set(columns) or not policy_active or whole_table:
            raise RuntimeError(f"Folder verifier requires scoped column reads with enforced RLS on {table}")

    for signature in _VERIFIER_CANON_FUNCTIONS:
        if not check:
            connection.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(sql.SQL(signature), target)
            )
        access = connection.execute(
            "SELECT has_function_privilege(%s,%s,'EXECUTE'), has_function_privilege('public',%s,'EXECUTE'), "
            "has_function_privilege(%s,%s,'EXECUTE WITH GRANT OPTION')",
            (role, signature, signature, role, signature),
        ).fetchone()
        if access != (True, False, False):
            raise RuntimeError("Folder verifier requires explicit nondelegable native function grants")

    excess = connection.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE (n.nspname ~ '^(koinon|lattice|pyfly|firefly|canon|flyquery)(_|$)' OR "
        "(n.nspname='public' AND c.relname ~ '^(koinon|lattice|pyfly|firefly|canon|flyquery)_')) "
        "AND c.relkind IN ('r','p','v','m','f') AND ("
        "((n.nspname<>'public' OR NOT c.relname=ANY(%s)) AND has_any_column_privilege(%s,c.oid,'SELECT')) OR "
        "has_any_column_privilege(%s,c.oid,'SELECT WITH GRANT OPTION,INSERT,UPDATE,REFERENCES') OR "
        "has_table_privilege(%s,c.oid,'DELETE,TRUNCATE,TRIGGER,MAINTAIN')) LIMIT 1",
        (list(_VERIFIER_CANON_COLUMNS), role, role, role),
    ).fetchone()
    if excess:
        raise RuntimeError(f"Native folder verifier has unexpected access to {excess[0]}")
    functions = [
        connection.execute("SELECT %s::regprocedure::oid", (name,)).fetchone()[0]
        for name in _VERIFIER_CANON_FUNCTIONS
    ]
    invalid = connection.execute(
        "SELECT EXISTS(SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode(p.proacl) g WHERE "
        "g.grantee=to_regrole(quote_ident(%s)) AND NOT p.oid=ANY(%s)) OR EXISTS(SELECT FROM pg_proc p CROSS JOIN "
        "LATERAL aclexplode(p.proacl) g WHERE p.oid=%s::regprocedure AND g.grantee<>p.proowner "
        "AND g.grantee<>to_regrole(quote_ident(%s)))",
        (role, functions, _VERIFIER_CANON_FUNCTIONS[1], role),
    ).fetchone()[0]
    if invalid:
        raise RuntimeError("Unexpected native folder verifier function or schema privilege")


def _folder_verifier_process(variable, fallback_role, configured_role):
    configured_name = os.environ.get(variable + "_ROLE")
    if configured_role and configured_name and configured_role != configured_name:
        raise ValueError("Configured folder verifier role names must agree")
    role = configured_role or configured_name
    if role and len(role.encode()) > 63:
        raise ValueError("The folder verifier role must fit a PostgreSQL identifier")
    uri = os.environ.get(variable + "_URL")
    if not uri:
        return role, None
    role = role or fallback_role
    try:
        url = make_url(uri)
    except Exception:
        raise ValueError("Invalid folder verifier connection configuration") from None
    if url.get_backend_name() != "postgresql" or url.username != role:
        raise ValueError("Folder verifier requires its configured PostgreSQL login")
    if set(url.query) - {"sslmode", "sslrootcert", "sslcert", "sslkey", "host", "port"}:
        raise ValueError("Unexpected folder verifier connection options")
    return role, url


def grant_folder_adoption_api(connection, role, *, check=False):
    """Expose the reviewed policy transition without granting verifier or worker privileges."""
    signatures = _ADOPTION_API + _installed_operation_functions(connection, _OPERATION_API)
    _grant_adoption_process_interface(connection, role, signatures, check=check)


def _grant_adoption_process_interface(connection, role, signatures, *, check):
    schema = "koinon_adoption"
    if connection.execute("SELECT to_regnamespace(%s)", (schema,)).fetchone()[0] is None:
        return
    if not check:
        target = sql.Identifier(role)
        connection.execute(sql.SQL("GRANT USAGE ON SCHEMA koinon_adoption TO {}").format(target))
        for signature in signatures:
            connection.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(sql.SQL(signature), target)
            )
    permissions = connection.execute(
        "SELECT has_schema_privilege(%s, %s, 'USAGE'), has_schema_privilege(%s, %s, 'CREATE'), "
        "has_schema_privilege('public', %s, 'USAGE')",
        (role, schema, role, schema, schema),
    ).fetchone()
    if permissions != (True, False, False):
        raise ValueError("Folder adoption requires private schema usage without creation privileges")
    allowed = {connection.execute("SELECT %s::regprocedure::oid", (name,)).fetchone()[0] for name in signatures}
    if connection.execute(
        "SELECT EXISTS (SELECT FROM pg_proc p "
        "CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) g "
        "WHERE p.oid = ANY(%s::oid[]) AND g.grantee <> p.proowner "
        "AND (g.grantee <> to_regrole(quote_ident(%s)) OR g.is_grantable))",
        (list(allowed), role),
    ).fetchone()[0]:
        raise ValueError("Folder adoption function has an unexpected grantee or grant option")
    for oid, public, executable, grantable in connection.execute(
        "SELECT oid, has_function_privilege('public', oid, 'EXECUTE'), "
        "has_function_privilege(%s, oid, 'EXECUTE'), "
        "has_function_privilege(%s, oid, 'EXECUTE WITH GRANT OPTION') "
        "FROM pg_proc WHERE pronamespace=%s::regnamespace", (role, role, schema),
    ):
        if public or grantable or executable != (oid in allowed):
            raise ValueError("Folder adoption process has unexpected function privileges")
    table_access = connection.execute(
        "SELECT EXISTS(SELECT FROM pg_class WHERE relnamespace=%s::regnamespace "
        "AND relkind IN ('r', 'p') AND (has_table_privilege(%s, oid, "
        "'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') "
        "OR has_any_column_privilege(%s, oid, 'SELECT,INSERT,UPDATE,REFERENCES')))",
        (schema, role, role),
    ).fetchone()[0]
    if table_access:
        raise ValueError("Folder adoption evidence must remain private to its verifier")


_FOLDER_OBSERVATION = "koinon_folder_worker_readiness"
_FOLDER_SENTINEL = "koinon_folder_retention_probes"
_FOLDER_EPOCHS = "public.koinon_folder_publication_epochs()"
_FOLDER_PROJECTION_MATCH = "public.koinon_folder_projection_matches(text,text,jsonb)"


def _clear_folder_table(connection, table, role, *, clear_public=True):
    relation = sql.Identifier("public", table)
    target = sql.Identifier(role)
    columns = connection.execute(
        "SELECT attname FROM pg_attribute WHERE attrelid=to_regclass(%s) AND attnum>0 AND NOT attisdropped",
        ("public." + table,),
    ).fetchall()
    grantees = sql.SQL("{}, PUBLIC").format(target) if clear_public else target
    connection.execute(sql.SQL("REVOKE ALL ON TABLE {} FROM {}").format(relation, grantees))
    connection.execute(
        sql.SQL("REVOKE ALL ({}) ON TABLE {} FROM {}").format(
            sql.SQL(",").join(sql.Identifier(name) for (name,) in columns), relation, grantees
        )
    )


def grant_folder_execution_role(connection, role, *, worker=False, check=False):
    """Give configured API and worker processes their installed readiness interface."""
    if not connection.execute("SELECT to_regprocedure(%s)", (_FOLDER_EPOCHS,)).fetchone()[0]:
        return
    target = sql.Identifier(role)
    privileges = {
        _FOLDER_OBSERVATION: ("SELECT", "INSERT", "UPDATE", "DELETE") if worker else ("SELECT",),
        _FOLDER_SENTINEL: ("SELECT", "INSERT", "UPDATE") if worker else (),
    }
    for table, actions in privileges.items():
        name = "public." + table
        if not check:
            _clear_folder_table(connection, table, role)
            if actions:
                connection.execute(
                    sql.SQL("GRANT {} ON TABLE {} TO {}").format(
                        sql.SQL(",").join(map(sql.SQL, actions)), sql.Identifier("public", table), target
                    )
                )
        for action in ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "TRIGGER", "REFERENCES"):
            public, actual = connection.execute(
                "SELECT has_table_privilege('public',%s,%s),has_table_privilege(%s,%s,%s)",
                (name, action, role, name, action),
            ).fetchone()
            if public or actual != (action in actions):
                raise ValueError("Folder execution table privileges differ from the configured role")
        if connection.execute(
            "SELECT has_any_column_privilege('public',%s,'SELECT,INSERT,UPDATE,REFERENCES')", (name,)
        ).fetchone()[0]:
            raise ValueError("Folder execution columns must remain private to configured process roles")
        _check_private_table_grants(
            connection, role, {name: {(action, None) for action in actions}}, label="folder execution"
        )
    for signature in (_FOLDER_EPOCHS, _FOLDER_PROJECTION_MATCH):
        if not connection.execute("SELECT to_regprocedure(%s)", (signature,)).fetchone()[0]:
            expanded = connection.execute(
                "SELECT EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass(%s) "
                "AND attname='worker_projection' AND NOT attisdropped)", ("public." + _FOLDER_OBSERVATION,)
            ).fetchone()[0]
            if expanded:
                raise ValueError("Workspace projection inspection function is missing")
            continue
        if not check:
            connection.execute(sql.SQL("REVOKE ALL ON FUNCTION {} FROM PUBLIC").format(sql.SQL(signature)))
            connection.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(sql.SQL(signature), target))
        if connection.execute(
            "SELECT has_function_privilege('public',%s,'EXECUTE'),has_function_privilege(%s,%s,'EXECUTE'),"
            "has_function_privilege(%s,%s,'EXECUTE WITH GRANT OPTION')",
            (signature, role, signature, role, signature),
        ).fetchone() != (False, True, False):
            raise ValueError("Folder readiness inspection requires a private process grant")

    status = "public.koinon_folder_publication_status(text,text,text,text)"
    if connection.execute("SELECT to_regprocedure(%s)", (status,)).fetchone()[0]:
        if not check:
            connection.execute(
                sql.SQL("REVOKE ALL ON FUNCTION {} FROM PUBLIC, {}").format(sql.SQL(status), target)
            )
            if not worker:
                connection.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(sql.SQL(status), target))
        if connection.execute(
            "SELECT has_function_privilege('public',%s,'EXECUTE'),has_function_privilege(%s,%s,'EXECUTE'),"
            "has_function_privilege(%s,%s,'EXECUTE WITH GRANT OPTION')",
            (status, role, status, role, status),
        ).fetchone() != (False, not worker, False):
            raise ValueError("Folder publication history requires a private API grant")


_FEED_UPDATES = {
    "koinon_content_feed_usage": ("reserved_bytes", "unresolved"),
    "koinon_content_feed_states": (
        "policy_id", "scope_sha256", "epoch", "cycle", "revision", "sequence", "mode", "resume_ciphertext",
        "baseline_run_id", "baseline_generation", "committed_ciphertext", "terminal_page_id", "raw_count", "outstanding", "reserved_bytes", "retry_at",
    ),
    "koinon_content_feed_pages": (),
    "koinon_content_feed_resolutions": (
        "state", "outcome", "object_id", "generation", "blocks_publication", "blocks_read", "affects_descendants",
        "attempts", "retry_at", "observation_id", "work_id",
    ),
    "koinon_content_feed_expansions": ("position", "resume_ciphertext", "complete"),
}


_FEED_RESOLUTIONS = "koinon_content_feed_resolutions"
_FEED_PUBLICATION_COLUMNS = ("tenant_id", "mapping_id", "item_id", "object_id", "state",
                             "blocks_publication", "affects_descendants")


def feed_decision_readers(primary, writer, executor):
    readers = {}
    if executor and executor != writer:
        readers[executor] = _FEED_PUBLICATION_COLUMNS
    if primary != writer:
        readers[primary] = (*_FEED_PUBLICATION_COLUMNS, "blocks_read")
    return readers


def check_provider_feed_grants(connection, primary, publisher=None, executor=None):
    """Verify the exact non-owner ACL, including individual columns and delegation rights."""
    rows = connection.execute(
        """
        SELECT c.relname, entries.column_name, role.rolname,
               acl.privilege_type, acl.is_grantable
        FROM pg_class c
        CROSS JOIN LATERAL (
            SELECT NULL::name AS column_name, c.relacl AS permissions
            UNION ALL
            SELECT a.attname, a.attacl FROM pg_attribute a
            WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped AND a.attacl IS NOT NULL
        ) entries
        LEFT JOIN LATERAL aclexplode(entries.permissions) acl ON acl.grantee <> c.relowner
        LEFT JOIN pg_roles role ON role.oid = acl.grantee
        WHERE c.relnamespace='public'::regnamespace AND c.relname=ANY(%s)
        """,
        (list(_FEED_UPDATES),),
    ).fetchall()
    if not rows:
        return  # Installations preceding the provider feed migration.
    writer = publisher or primary
    expected = set()
    for table, columns in _FEED_UPDATES.items():
        expected.add((table, None, writer, "SELECT"))
        expected.add((table, None, writer, "INSERT"))
        expected.update((table, column, writer, "UPDATE") for column in columns)
    for role, columns in feed_decision_readers(primary, writer, executor).items():
        expected.update((_FEED_RESOLUTIONS, column, role, "SELECT") for column in columns)
    actual = set()
    for table, column, grantee, action, grantable in rows:
        if action is None:
            continue
        if grantable or (table, column, grantee, action) not in expected:
            raise RuntimeError(f"Unexpected provider feed grants on {table} for {grantee or 'PUBLIC'}")
        actual.add((table, column, grantee, action))
    if expected != actual:
        raise RuntimeError("Provider feed grants differ from the required process privileges")


def provision_provider_feed(connection, primary, publisher, executor, *, configured_roles, check):
    if not check:
        tables = {row[0] for row in connection.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename=ANY(%s)",
            (list(_FEED_UPDATES),),
        )}
        if not tables:
            return
        if tables != _FEED_UPDATES.keys():
            raise RuntimeError("Incomplete provider feed schema")
        # Structured's original migration grants rights across the shared schema.
        # Limit this repair to known process roles and the five feed tables.
        roles = connection.execute(
            "SELECT rolname FROM pg_roles WHERE rolname=ANY(%s) AND rolname<>current_user",
            (sorted(configured_roles | {"flyquery_app", "flyquery_admin"}),),
        ).fetchall()
        writer = publisher or primary
        for table in sorted(tables):
            for (role,) in roles:
                if role != writer:
                    _clear_folder_table(connection, table, role, clear_public=False)
            grant_table(connection, table, writer)
        for role, columns in feed_decision_readers(primary, writer, executor).items():
            connection.execute(sql.SQL("GRANT SELECT ({}) ON {} TO {}").format(
                sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.Identifier("public", _FEED_RESOLUTIONS), sql.Identifier(role),
            ))
    check_provider_feed_grants(connection, primary, publisher, executor)


def check_metadata_delete_grants(connection, role, writer):
    table = "public.flyquery_metadata_delete_receipts"
    if not connection.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0]:
        return
    privileges = connection.execute(
        """SELECT has_function_privilege(role, 'public.koinon_delete_metadata(jsonb)', 'EXECUTE'),
            has_table_privilege(role, relation, 'SELECT') AND has_table_privilege(role, relation, 'INSERT'),
            has_any_column_privilege(role, relation, 'SELECT, INSERT'),
            has_any_column_privilege(role, relation, 'UPDATE, REFERENCES')
                OR has_table_privilege(role, relation, 'DELETE, TRUNCATE, TRIGGER')
                OR has_any_column_privilege(role, relation, 'SELECT WITH GRANT OPTION, INSERT WITH GRANT OPTION')
                OR has_function_privilege(role,'public.koinon_delete_metadata(jsonb)','EXECUTE WITH GRANT OPTION')
            FROM (SELECT %s::name role, %s::text relation) privileges""",
        (role, table),
    ).fetchone()
    if privileges != (writer, writer, writer, False):
        raise RuntimeError("Structured metadata deletion privileges differ from the configured boundary")


_METADATA_RESULT_TABLE = "public.flyquery_metadata_command_results"
_METADATA_RESULT_FUNCTION = "public.koinon_record_metadata_result(jsonb,integer,uuid)"


def check_metadata_result_grants(connection, role, writer):
    if not connection.execute("SELECT to_regclass(%s)", (_METADATA_RESULT_TABLE,)).fetchone()[0]:
        return
    rights = connection.execute(
        """SELECT has_function_privilege(role, signature, 'EXECUTE'),
                  has_table_privilege(role, relation, 'SELECT'),
                  has_any_column_privilege(role, relation, 'SELECT'),
                  has_any_column_privilege(role, relation, 'INSERT, UPDATE, REFERENCES, SELECT WITH GRANT OPTION')
                    OR has_table_privilege(role, relation, 'DELETE, TRUNCATE, TRIGGER')
                    OR has_function_privilege(role, signature, 'EXECUTE WITH GRANT OPTION')
                    OR has_table_privilege(role, storage, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')
                    OR has_any_column_privilege(role, storage, 'SELECT, INSERT, UPDATE, REFERENCES')
             FROM (SELECT %s::name role, %s::text relation, %s::text signature,
                          'structured_revision.metadata_command_results'::regclass storage) scope""",
        (role, _METADATA_RESULT_TABLE, _METADATA_RESULT_FUNCTION),
    ).fetchone()
    if rights != (writer, writer, writer, False):
        raise RuntimeError("Structured command result privileges differ from the configured boundary")


def grant_metadata_result_access(connection, role, writer):
    if not connection.execute("SELECT to_regclass(%s)", (_METADATA_RESULT_TABLE,)).fetchone()[0]:
        return
    _clear_folder_table(connection, "flyquery_metadata_command_results", role)
    function = sql.SQL(_METADATA_RESULT_FUNCTION)
    target = sql.Identifier(role)
    connection.execute(sql.SQL("REVOKE ALL ON FUNCTION {} FROM {}, PUBLIC").format(function, target))
    if writer:
        connection.execute(sql.SQL("GRANT SELECT ON public.flyquery_metadata_command_results TO {}").format(target))
        connection.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(function, target))


def grant_table(connection, table, role, *, document_control=False, structured_writer=False):
    if table == "flyquery_metadata_delete_receipts":
        _clear_folder_table(connection, table, role)
        target = sql.Identifier(role)
        connection.execute(sql.SQL(
            "REVOKE ALL ON FUNCTION public.koinon_delete_metadata(jsonb) FROM {}, PUBLIC"
        ).format(target))
        if structured_writer:
            connection.execute(sql.SQL(
                "GRANT SELECT, INSERT ON public.flyquery_metadata_delete_receipts TO {}"
            ).format(target))
            connection.execute(sql.SQL(
                "GRANT EXECUTE ON FUNCTION public.koinon_delete_metadata(jsonb) TO {}"
            ).format(target))
        return
    if table in _FEED_UPDATES:
        _clear_folder_table(connection, table, role)
        relation, target = sql.Identifier("public", table), sql.Identifier(role)
        connection.execute(sql.SQL("GRANT SELECT, INSERT ON {} TO {}").format(relation, target))
        if columns := _FEED_UPDATES[table]:
            connection.execute(sql.SQL("GRANT UPDATE ({}) ON {} TO {}").format(
                sql.SQL(", ").join(map(sql.Identifier, columns)), relation, target,
            ))
        return
    if table in {"koinon_memory_attachment_attestations", "koinon_memory_origin_attestations"}:
        _clear_folder_table(connection, table, role)
        return
    if table in {_FOLDER_OBSERVATION, _FOLDER_SENTINEL}:
        _clear_folder_table(connection, table, role)
        return
    if table == "koinon_content_structure_publications":
        from koinon.integrations.content_sources.structure_publication_guards import (
            READ_ENTRYPOINTS,
        )

        target, relation = sql.Identifier(role), sql.Identifier(table)
        connection.execute(sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(relation, target))
        columns = connection.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s",
            (table,),
        ).fetchall()
        connection.execute(
            sql.SQL("REVOKE ALL ({}) ON TABLE public.{} FROM {}").format(
                sql.SQL(",").join(sql.Identifier(column) for (column,) in columns),
                relation,
                target,
            )
        )
        connection.execute(sql.SQL("GRANT SELECT ON TABLE public.{} TO {}").format(relation, target))
        _grant_adoption_reader(connection, role)
        for signature in READ_ENTRYPOINTS:
            connection.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION public.{} TO {}").format(sql.SQL(signature), target)
            )
        return
    if table in {"koinon_source_account_operations", "koinon_source_account_waiters"}:
        target, relation = sql.Identifier(role), sql.Identifier(table)
        connection.execute(sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(relation, target))
        connection.execute(
            sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.{} TO {}").format(relation, target)
        )
        return
    if table in RELEASE_PROOF_TABLES:
        target, relation = sql.Identifier(role), sql.Identifier(table)
        connection.execute(sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(relation, target))
        columns = connection.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND "
            "table_name=%s",
            (table,),
        ).fetchall()
        connection.execute(
            sql.SQL("REVOKE ALL ({}) ON TABLE public.{} FROM {}").format(
                sql.SQL(",").join(sql.Identifier(column) for (column,) in columns),
                relation,
                target,
            )
        )
        connection.execute(sql.SQL("GRANT SELECT ON TABLE public.{} TO {}").format(relation, target))
        if table == "koinon_answer_release_proofs":
            connection.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION public.koinon_compare_release_proofs(jsonb) TO {}").format(
                    target
                )
            )
            connection.execute(
                sql.SQL(
                    "GRANT EXECUTE ON FUNCTION public.koinon_compare_release_context(jsonb) TO {}"
                ).format(target)
            )
        return
    if table in {
        "koinon_content_mapping_validations",
        "koinon_content_mapping_validation_entries",
    }:
        target, relation = sql.Identifier(role), sql.Identifier(table)
        connection.execute(sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(relation, target))
        connection.execute(
            sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.{} TO {}").format(relation, target)
        )
        # Row guards retain live recovery identities and require fenced payload cleanup.
        # TRUNCATE and schema ownership are deliberately not granted.
        return
    if table == "koinon_content_publication_transactions":
        connection.execute(
            sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )
        connection.execute(
            sql.SQL(
                "GRANT EXECUTE ON FUNCTION public.koinon_open_source_publication(text,jsonb) TO {}"
            ).format(sql.Identifier(role))
        )
        return
    if table in {
        "koinon_catalog_history_identities",
        "koinon_catalog_history_edges",
        "lattice_audit",
    }:
        target, relation = sql.Identifier(role), sql.Identifier(table)
        connection.execute(sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(relation, target))
        columns = connection.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s",
            (table,),
        ).fetchall()
        connection.execute(
            sql.SQL("REVOKE ALL ({}) ON TABLE public.{} FROM {}").format(
                sql.SQL(",").join(sql.Identifier(column) for (column,) in columns),
                relation,
                target,
            )
        )
        privileges = "SELECT, INSERT" if table == "lattice_audit" else "SELECT"
        connection.execute(
            sql.SQL("GRANT {} ON TABLE public.{} TO {}").format(sql.SQL(privileges), relation, target)
        )
        return
    if table in {
        "koinon_content_connections",
        "koinon_content_authorizations",
        "koinon_content_mappings",
        "koinon_content_objects",
        "koinon_content_imports",
        "koinon_content_publication_baselines",
        "koinon_content_publication_targets",
        "koinon_content_policies",
        "koinon_content_sync_states",
        "koinon_content_sync_runs",
        "koinon_content_sync_work",
        "koinon_content_sync_observations",
        "koinon_content_sync_completion_evidence",
        "koinon_content_file_processing_resolutions",
        "koinon_content_original_reservations",
        "koinon_content_original_versions",
        "koinon_content_folder_bindings",
        "koinon_content_folder_publications",
        "koinon_content_imported_assets",
        "koinon_content_imported_versions",
        "koinon_content_reader_sets",
        "koinon_content_reader_selections",
        "koinon_content_reader_operations",
        "koinon_content_control_operations",
        "koinon_content_policy_operations",
        "flyquery_metadata_provenance",
    }:
        if table == "koinon_content_connections" and connection.execute(
            "SELECT to_regprocedure(%s)", (_SOURCE_CREDENTIAL_PRESENT,)
        ).fetchone()[0]:
            grant_source_credential_presence(connection, role)
        target, relation = sql.Identifier(role), sql.Identifier(table)
        connection.execute(sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(relation, target))
        columns = connection.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s",
            (table,),
        ).fetchall()
        connection.execute(
            sql.SQL("REVOKE ALL ({}) ON TABLE public.{} FROM {}").format(
                sql.SQL(",").join(sql.Identifier(column) for (column,) in columns),
                relation,
                target,
            )
        )
        connection.execute(sql.SQL("GRANT SELECT, INSERT ON TABLE public.{} TO {}").format(relation, target))
        if table in {
            "koinon_content_publication_targets",
            "koinon_content_sync_observations",
            "koinon_content_sync_completion_evidence",
            "koinon_content_file_processing_resolutions",
            "koinon_content_original_reservations",
            "koinon_content_original_versions",
            "koinon_content_imported_assets",
            "koinon_content_imported_versions",
            "koinon_content_folder_publications",
            "koinon_content_reader_selections",
            "koinon_content_reader_operations",
            "koinon_content_control_operations",
            "koinon_content_policy_operations",
            "flyquery_metadata_provenance",
        }:
            return
        update = "UPDATE(receipt_json,committed_at)" if table == "koinon_content_imports" else "UPDATE"
        if table == "koinon_content_publication_baselines":
            update = "UPDATE(descriptor_json,acknowledgement_json)"
            connection.execute(
                sql.SQL(
                    "GRANT EXECUTE ON FUNCTION public.koinon_open_source_publication(text,jsonb),"
                    " public.koinon_publication_current(text,text) TO {}"
                ).format(target)
            )
        if table == "koinon_content_policies":
            update = "UPDATE(accepted_by,accepted_session_hash,accepted_operation_id,accepted_at)"
        connection.execute(
            sql.SQL("GRANT {} ON TABLE public.{} TO {}").format(sql.SQL(update), relation, target)
        )
        return
    if table in {
        "canon_readiness_generations",
        "canon_readiness_changes",
        "canon_readiness_pending",
        "koinon_knowledge_readiness_generations",
        "koinon_knowledge_readiness_changes",
        "koinon_knowledge_readiness_pending",
    }:
        target, relation = sql.Identifier(role), sql.Identifier(table)
        connection.execute(sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(relation, target))
        columns = connection.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s",
            (table,),
        ).fetchall()
        connection.execute(
            sql.SQL("REVOKE ALL ({}) ON TABLE public.{} FROM {}").format(
                sql.SQL(",").join(sql.Identifier(column) for (column,) in columns),
                relation,
                target,
            )
        )
        if table.endswith("_pending"):
            return
        connection.execute(sql.SQL("GRANT SELECT ON TABLE public.{} TO {}").format(relation, target))
        if table.endswith("_generations"):
            connection.execute(
                sql.SQL("GRANT UPDATE(fence) ON TABLE public.{} TO {}").format(relation, target)
            )
        if table == "canon_readiness_generations":
            connection.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION public.koinon_ensure_canon_readiness(text) TO {}").format(
                    target
                )
            )
        if table == "koinon_knowledge_readiness_generations":
            connection.execute(
                sql.SQL(
                    "GRANT EXECUTE ON FUNCTION public.koinon_lock_knowledge_readiness(text,bigint) TO {}"
                ).format(target)
            )
        return
    if table in {
        "koinon_knowledge_mode_index_attempts",
        "koinon_knowledge_mode_index_resolutions",
    }:
        target, relation = sql.Identifier(role), sql.Identifier(table)
        connection.execute(sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(relation, target))
        columns = connection.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s",
            (table,),
        ).fetchall()
        connection.execute(
            sql.SQL("REVOKE ALL ({}) ON TABLE public.{} FROM {}").format(
                sql.SQL(",").join(sql.Identifier(column) for (column,) in columns),
                relation,
                target,
            )
        )
        connection.execute(sql.SQL("GRANT SELECT, INSERT ON TABLE public.{} TO {}").format(relation, target))
        if table.endswith("_resolutions"):
            connection.execute(
                sql.SQL("GRANT UPDATE(status,revision,updated_at) ON TABLE public.{} TO {}").format(
                    relation, target
                )
            )
        return
    if table in EMAIL_RECOVERY_TABLES:
        target = sql.Identifier(role)
        relation = sql.Identifier(table)
        connection.execute(sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(relation, target))
        names = connection.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position",
            (table,),
        ).fetchall()
        if not names:
            raise RuntimeError("Apply the email recovery migration before provisioning its privileges")
        columns = sql.SQL(", ").join(sql.Identifier(name) for (name,) in names)
        connection.execute(
            sql.SQL("REVOKE UPDATE ({}) ON TABLE public.{} FROM {}").format(columns, relation, target)
        )
        connection.execute(sql.SQL("GRANT SELECT, INSERT ON TABLE public.{} TO {}").format(relation, target))
        return
    if table == "koinon_operator_delivery_contacts":
        from koinon.communications.contact_guards import (
            BINDING_COLUMNS,
            IMMUTABLE_COLUMNS,
            OBSERVATION_COLUMNS,
        )

        connection.execute(
            sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )
        columns = sql.SQL(", ").join(
            sql.Identifier(name)
            for name in (
                *IMMUTABLE_COLUMNS,
                *OBSERVATION_COLUMNS,
                *BINDING_COLUMNS,
                "revision",
            )
        )
        for privilege in ("INSERT", "UPDATE"):
            connection.execute(
                sql.SQL("REVOKE {} ({}) ON TABLE public.{} FROM {}").format(
                    sql.SQL(privilege),
                    columns,
                    sql.Identifier(table),
                    sql.Identifier(role),
                )
            )
        connection.execute(
            sql.SQL("GRANT SELECT, UPDATE ({}) ON TABLE public.{} TO {}").format(
                sql.SQL(", ").join(sql.Identifier(name) for name in BINDING_COLUMNS),
                sql.Identifier(table),
                sql.Identifier(role),
            )
        )
        return
    if table == "koinon_installation_runs":
        connection.execute(
            sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )
        return
    if table == "koinon_bootstrap_contacts":
        from koinon.communications.bootstrap_guards import IMMUTABLE_CONTACT_COLUMNS

        connection.execute(
            sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )
        columns = sql.SQL(", ").join(
            sql.Identifier(name) for name in (*IMMUTABLE_CONTACT_COLUMNS, "canonical_subject")
        )
        for privilege in ("INSERT", "UPDATE"):
            connection.execute(
                sql.SQL("REVOKE {} ({}) ON TABLE public.{} FROM {}").format(
                    sql.SQL(privilege),
                    columns,
                    sql.Identifier(table),
                    sql.Identifier(role),
                )
            )
        connection.execute(
            sql.SQL("GRANT SELECT, UPDATE (canonical_subject) ON TABLE public.{} TO {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )
        return
    if table == "koinon_bootstrap_identity_grants":
        from koinon.bootstrap.entities import ACTIVATION_COLUMNS, IMMUTABLE_COLUMNS

        connection.execute(
            sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )
        columns = sql.SQL(", ").join(
            sql.Identifier(name) for name in (*IMMUTABLE_COLUMNS, *ACTIVATION_COLUMNS)
        )
        for privilege in ("INSERT", "UPDATE"):
            connection.execute(
                sql.SQL("REVOKE {} ({}) ON TABLE public.{} FROM {}").format(
                    sql.SQL(privilege),
                    columns,
                    sql.Identifier(table),
                    sql.Identifier(role),
                )
            )
        connection.execute(
            sql.SQL("GRANT SELECT ON TABLE public.{} TO {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )
        connection.execute(
            sql.SQL("GRANT UPDATE ({}) ON TABLE public.{} TO {}").format(
                sql.SQL(", ").join(sql.Identifier(name) for name in ACTIVATION_COLUMNS),
                sql.Identifier(table),
                sql.Identifier(role),
            )
        )
        return
    if table in {"pyfly_mcp_sessions", "pyfly_mcp_session_admission"}:
        connection.execute(
            sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )
        privileges = (
            "SELECT,INSERT,UPDATE,DELETE" if table == "pyfly_mcp_sessions" else "SELECT,INSERT,UPDATE"
        )
        connection.execute(
            sql.SQL("GRANT {} ON TABLE public.{} TO {}").format(
                sql.SQL(privileges), sql.Identifier(table), sql.Identifier(role)
            )
        )
        return
    immutable = (
        table.startswith(("flyquery_lineage_", "flyquery_coordinate_"))
        or table == "flyquery_snapshot_lineage"
        or table
        in {
            "canon_knowledge_version_evidence",
            "canon_knowledge_version_chunks",
            "canon_source_artifacts",
            "canon_source_versions",
            "canon_source_extractions",
            "canon_source_parts",
            "canon_source_transform_steps",
            "canon_source_lineage_events",
            "koinon_mcp_read_receipts",
            "koinon_chat_memory_manifests",
            "koinon_installation_identity",
            "koinon_activity_events",
            "koinon_activity_coverage",
            "koinon_bulk_table_reservations",
            "koinon_query_batch_references",
            "koinon_welcome_recoveries",
            "koinon_email_provider_bindings",
            "koinon_email_operation_inspections",
            "koinon_email_operation_observations",
        }
    )
    receipt = table in {
        "koinon_bulk_batches",
        "koinon_bulk_items",
        "koinon_bulk_uploads",
        "koinon_bulk_quotas",
        "canon_curated_heads",
        "canon_knowledge_commits",
        "canon_source_heads",
        "koinon_organization_chat_settings",
        "koinon_organization_branding",
        "koinon_organization_people",
        "koinon_corporate_profile_snapshots",
        "koinon_organization_presentation_preferences",
        "koinon_organization_directory_settings",
        "koinon_organization_profile_mappings",
        "koinon_external_knowledge_reviews",
        "koinon_external_file_reviews",
        "koinon_bulk_upload_states",
        "koinon_bulk_recoveries",
        "flyquery_bulk_operations",
        "koinon_query_batches",
        "koinon_query_batch_items",
        "flyquery_bulk_query_operations",
        "koinon_mcp_oauth_clients",
        "koinon_email_invitations",
        "koinon_communication_identities",
        "koinon_communication_outbox",
        "koinon_notifications",
        "koinon_notification_preferences",
        "koinon_communication_policies",
        "koinon_welcome_admissions",
        "koinon_digest_subscriptions",
    }
    outbox = table.startswith("canon_knowledge_outbox_")
    if immutable or receipt or outbox:
        connection.execute(
            sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )
        privileges = (
            "SELECT,INSERT"
            if immutable
            else "SELECT,INSERT,UPDATE"
            if receipt
            else "SELECT,INSERT"
            if table.endswith(("_events", "_deliveries"))
            else "SELECT"
            if table.endswith("_consumers")
            else None
        )
        if privileges:
            connection.execute(
                sql.SQL("GRANT {} ON TABLE public.{} TO {}").format(
                    sql.SQL(privileges), sql.Identifier(table), sql.Identifier(role)
                )
            )
        if table == "koinon_installation_identity":
            # Row locks require one UPDATE column; database guards reject every actual mutation.
            connection.execute(
                sql.SQL(
                    "REVOKE UPDATE (singleton, installation_id, created_at) ON TABLE public.{} FROM {}"
                ).format(sql.Identifier(table), sql.Identifier(role))
            )
            connection.execute(
                sql.SQL("GRANT UPDATE (singleton) ON TABLE public.{} TO {}").format(
                    sql.Identifier(table), sql.Identifier(role)
                )
            )
        return
    if table == "canon_index_provisions":
        connection.execute(
            sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(
                sql.Identifier(table), sql.Identifier(role)
            )
        )
        connection.execute(
            sql.SQL(
                "REVOKE ALL ON FUNCTION public.koinon_provision_document_index(text,text,text) FROM {}"
            ).format(sql.Identifier(role))
        )
        if document_control:
            connection.execute(
                sql.SQL("GRANT SELECT,INSERT ON TABLE public.{} TO {}").format(
                    sql.Identifier(table), sql.Identifier(role)
                )
            )
            connection.execute(
                sql.SQL(
                    "GRANT EXECUTE ON FUNCTION public.koinon_provision_document_index(text,text,text) TO {}"
                ).format(sql.Identifier(role))
            )
        return
    connection.execute(
        sql.SQL("GRANT SELECT,INSERT,UPDATE,DELETE ON TABLE public.{} TO {}").format(
            sql.Identifier(table), sql.Identifier(role)
        )
    )


def grant_sequence(connection, name, role):
    publisher = name.startswith("canon_knowledge_outbox_") or name in {
        "koinon_source_account_fence_seq",
        "koinon_source_account_ticket_seq",
    }
    if publisher:
        connection.execute(
            sql.SQL("REVOKE ALL ON SEQUENCE public.{} FROM {}").format(
                sql.Identifier(name), sql.Identifier(role)
            )
        )
    connection.execute(
        sql.SQL("GRANT {} ON SEQUENCE public.{} TO {}").format(
            sql.SQL("USAGE" if publisher else "USAGE,SELECT"),
            sql.Identifier(name),
            sql.Identifier(role),
        )
    )


CONTACT_OPERATOR_READ_TABLES = (
    "lattice_tenants",
    "lattice_memberships",
    "koinon_identity_providers",
    "koinon_identity_mappings",
    "koinon_identity_grants",
    "koinon_bootstrap_identity_grants",
    "koinon_bootstrap_contacts",
    "koinon_communication_policies",
)
CONTACT_OPERATOR_APPEND_TABLES = (
    "lattice_audit",
    "koinon_communication_outbox",
    "koinon_welcome_recoveries",
    "koinon_email_provider_bindings",
    "koinon_email_operation_inspections",
    "koinon_email_operation_observations",
)


def _contact_operator_role(connection, role):
    flags = connection.execute(
        "SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb,rolreplication,rolinherit "
        "FROM pg_roles WHERE rolname=%s",
        (role,),
    ).fetchone()
    memberships = connection.execute(
        "SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=%s LIMIT 1",
        (role,),
    ).fetchone()
    creates = connection.execute(
        "SELECT has_schema_privilege(%s,'public','CREATE'),"
        "has_database_privilege(%s,current_database(),'CREATE')",
        (role, role),
    ).fetchone()
    if flags != (False,) * 6 or memberships is not None or creates != (False, False):
        raise ValueError(
            "Contact operator requires a distinct NOINHERIT role without elevated flags, parents or DDL"
        )


def check_contact_operator(connection, role, *, dependencies=True):
    from koinon.communications.contact_guards import (
        OBSERVATION_COLUMNS,
    )

    _contact_operator_role(connection, role)
    allowed_updates = {
        "koinon_operator_delivery_contacts": {*OBSERVATION_COLUMNS, "revision"},
        "lattice_tenants": {"id"},
    }
    append = {"koinon_operator_delivery_contacts", *CONTACT_OPERATOR_APPEND_TABLES}
    required = [
        "koinon_operator_delivery_contacts",
        *(CONTACT_OPERATOR_READ_TABLES + CONTACT_OPERATOR_APPEND_TABLES if dependencies else ()),
    ]
    for table in required:
        result = connection.execute(
            "SELECT has_table_privilege(%s,%s,'SELECT'),has_table_privilege(%s,%s,'INSERT'),"
            "has_table_privilege(%s,%s,'DELETE'),has_table_privilege(%s,%s,'TRUNCATE')",
            (role, "public." + table) * 4,
        ).fetchone()
        if result != (True, table in append, False, False):
            raise RuntimeError("Contact operator table privileges require review")
        columns = connection.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema='public' AND table_name=%s",
            (table,),
        ).fetchall()
        for (name,) in columns:
            permitted = name in allowed_updates.get(table, set())
            actual = connection.execute(
                "SELECT has_column_privilege(%s,%s,%s,'UPDATE')",
                (role, "public." + table, name),
            ).fetchone()[0]
            if actual != permitted:
                raise RuntimeError("Contact operator column privileges require review")
    if dependencies:
        tables = connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'").fetchall()
        for (table,) in tables:
            if table in required or not table.startswith(
                ("lattice_", "koinon_", "pyfly_", "firefly_", "canon_", "flyquery_")
            ):
                continue
            privileges = connection.execute(
                "SELECT has_table_privilege(%s,%s,'INSERT'),has_any_column_privilege(%s,%s,'UPDATE'),"
                "has_table_privilege(%s,%s,'DELETE'),has_table_privilege(%s,%s,'TRUNCATE')",
                (role, "public." + table) * 4,
            ).fetchone()
            if any(privileges):
                raise RuntimeError("Contact operator has unrelated runtime mutation privileges")


def grant_contact_operator(connection, role, *, dependencies=True):
    from koinon.communications.contact_guards import (
        BINDING_COLUMNS,
        IMMUTABLE_COLUMNS,
        OBSERVATION_COLUMNS,
    )

    _contact_operator_role(connection, role)
    table, target = (
        sql.Identifier("koinon_operator_delivery_contacts"),
        sql.Identifier(role),
    )
    connection.execute(sql.SQL("REVOKE ALL ON TABLE public.{} FROM {}").format(table, target))
    columns = sql.SQL(", ").join(
        sql.Identifier(name)
        for name in (
            *IMMUTABLE_COLUMNS,
            *OBSERVATION_COLUMNS,
            *BINDING_COLUMNS,
            "revision",
        )
    )
    for privilege in ("INSERT", "UPDATE"):
        connection.execute(
            sql.SQL("REVOKE {} ({}) ON TABLE public.{} FROM {}").format(
                sql.SQL(privilege), columns, table, target
            )
        )
    permitted = sql.SQL(", ").join(sql.Identifier(name) for name in (*OBSERVATION_COLUMNS, "revision"))
    connection.execute(
        sql.SQL("GRANT SELECT, INSERT, UPDATE ({}) ON TABLE public.{} TO {}").format(permitted, table, target)
    )
    if dependencies:
        for name in CONTACT_OPERATOR_READ_TABLES + CONTACT_OPERATOR_APPEND_TABLES:
            connection.execute(
                sql.SQL("GRANT SELECT ON TABLE public.{} TO {}").format(sql.Identifier(name), target)
            )
        connection.execute(sql.SQL("GRANT UPDATE (id) ON TABLE public.lattice_tenants TO {}").format(target))
        for name in CONTACT_OPERATOR_APPEND_TABLES:
            connection.execute(
                sql.SQL("GRANT INSERT ON TABLE public.{} TO {}").format(sql.Identifier(name), target)
            )
    check_contact_operator(connection, role, dependencies=dependencies)


RELEASE_PROOF_TABLES = (
    "koinon_answer_release_proofs",
    "koinon_answer_release_proof_pins",
    "koinon_answer_release_proof_sources",
    "koinon_answer_release_projection_jobs",
    "koinon_answer_release_coverage_epochs",
    "koinon_answer_release_coverage_jobs",
    "koinon_answer_release_projection_retries",
    "koinon_answer_release_projection_classifications",
    "koinon_answer_memory_attestations",
    "koinon_answer_memory_manifests",
    "koinon_answer_memory_dependencies",
    "koinon_answer_memory_pins",
    "koinon_answer_memory_turns",
    "koinon_memory_origin_attestations",
    "koinon_release_integrity_revision",
    "koinon_memory_preparations",
    "koinon_release_coverage_audits",
    "koinon_release_audit_unresolved",
)
RELEASE_PROOF_ENTRYPOINTS = {
    "publisher": (
        "koinon_capture_release_proof(text)",
        "koinon_publish_release_proof(text,text,text,integer)",
        "koinon_prepare_memory_publication(text,text,integer)",
        "koinon_prepare_release_memory(text,text,text,integer,text,integer)",
        "koinon_publish_release_memory(jsonb,text,text,integer,text,integer)",
    ),
    "maintenance": (
        "koinon_capture_release_proof(text)",
        "koinon_prepare_release_backfill(text,text,text,integer)",
        "koinon_backfill_release_proof(text,text,text,text,integer)",
        "koinon_claim_release_projection(text,text,text)",
        "koinon_release_projection_candidates(text,text,integer,integer)",
        "koinon_checkpoint_release_projection(text,text,integer,text,timestamptz,text)",
        "koinon_claim_release_coverage(text,text,text,text)",
        "koinon_release_coverage_candidates(text,text,integer,integer,boolean)",
        "koinon_defer_release_projection(text,text,integer,text,timestamptz,text)",
        "koinon_checkpoint_release_coverage(text,text,integer,text,timestamptz,text)",
        "koinon_release_projection_coverage(text)",
        "koinon_prepare_release_memory(text,text,text,integer,text,integer)",
        "koinon_publish_release_memory(jsonb,text,text,integer,text,integer)",
    ),
    "api": (),
    "executor": (),
}


def grant_release_proof_role(connection, role, *, kind, check=False):
    """Grant explicit existing process identities, never create credentials here."""
    if kind not in RELEASE_PROOF_ENTRYPOINTS:
        raise ValueError("Unknown answer proof process kind")
    row = connection.execute(
        "SELECT "
        "rolcanlogin,rolsuper,rolinherit,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM "
        "pg_roles WHERE rolname=%s",
        (role,),
    ).fetchone()
    if row != (True, False, False, False, False, False, False):
        raise RuntimeError("Proof process requires an existing ordinary LOGIN NOINHERIT role")
    if connection.execute(
        "SELECT EXISTS(SELECT FROM pg_auth_members WHERE roleid=(SELECT oid FROM pg_roles WHERE "
        "rolname=%s) OR member=(SELECT oid FROM pg_roles WHERE rolname=%s))",
        (role, role),
    ).fetchone()[0]:
        raise RuntimeError("Proof process roles must be isolated from SET ROLE and inherited privileges")
    target = sql.Identifier(role)
    allowed = set(RELEASE_PROOF_ENTRYPOINTS[kind]) | {
        "koinon_compare_release_proofs(jsonb)",
        "koinon_compare_release_context(jsonb)",
        "koinon_release_native_hash(text,jsonb)",
    }
    if kind == "executor":
        allowed.clear()
    from koinon.answers import release_audit_sql
    from koinon.answers.release_proof_guards import (
        COVERAGE_FUNCTIONS,
        FUNCTIONS,
        INTEGRITY_FUNCTIONS,
        MEMORY_FENCE_FUNCTIONS,
        MEMORY_FUNCTIONS,
        MEMORY_WRITER_ROLE_FUNCTIONS,
    )

    if kind == "maintenance":
        allowed.update(release_audit_sql.ENTRYPOINTS)
    original_writers = (
        "koinon_prepare_memory_originals(text,text,text,integer,text,integer,boolean)",
        "koinon_prepare_memory_origin(text,text,text,integer,text,integer,text,boolean,text,boolean)",
        "koinon_publish_memory_originals(jsonb,jsonb,text,text,integer,text,integer)",
        "koinon_publish_source_originals(text,jsonb,text,text,integer,text,integer)",
    )
    recorded_part_reader = "koinon_compare_recorded_part_originals(text,text,jsonb,jsonb)"
    if kind == "api":
        allowed.add(recorded_part_reader)
    original_helpers = (
        recorded_part_reader,
        "koinon_original_attachment_groups(jsonb,boolean)",
        "koinon_original_origin_material(jsonb,text,boolean,text,boolean)",
        "koinon_matching_memory_originals(jsonb,text,boolean,text)",
    )
    if kind in {"publisher", "maintenance"}:
        allowed.update(original_writers)
    signatures = dict((
        *FUNCTIONS, *COVERAGE_FUNCTIONS, *MEMORY_FUNCTIONS, *INTEGRITY_FUNCTIONS,
        *MEMORY_FENCE_FUNCTIONS, *MEMORY_WRITER_ROLE_FUNCTIONS,
    ))
    audit_helpers = (
        "koinon_lock_release_audit(text,text,integer)",
        "koinon_audit_exact_memory(text[])",
        "koinon_release_audit_budget(text[])",
        "koinon_release_audit_claim_value(public.koinon_release_coverage_audits)",
    )
    functions = tuple(
        signature
        for signature in (*signatures, *release_audit_sql.ENTRYPOINTS, *audit_helpers, *original_writers, *original_helpers)
        if connection.execute("SELECT to_regprocedure(%s)", ("public." + signature,)).fetchone()[0] is not None
    )
    tables = tuple(
        table
        for table in (*RELEASE_PROOF_TABLES, "koinon_memory_attachment_attestations")
        if connection.execute("SELECT to_regclass(%s)", ("public." + table,)).fetchone()[0] is not None
    )

    if not check:
        for table in tables:
            if kind == "executor":
                _clear_folder_table(connection, table, role, clear_public=False)
            else:
                grant_table(connection, table, role)
        connection.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(target))
        for signature in functions:
            connection.execute(
                sql.SQL("REVOKE ALL ON FUNCTION public.{} FROM {}").format(sql.SQL(signature), target)
            )
            if signature in allowed:
                connection.execute(
                    sql.SQL("GRANT EXECUTE ON FUNCTION public.{} TO {}").format(sql.SQL(signature), target)
                )
        if kind == "maintenance":
            for table in (
                "koinon_chat_threads",
                "koinon_chat_runs",
                "koinon_chat_messages",
                "koinon_chat_tool_results",
                "koinon_chat_events",
                "koinon_chat_memory_manifests",
            ):
                connection.execute(
                    sql.SQL("GRANT SELECT ON TABLE public.{} TO {}").format(sql.Identifier(table), target)
                )
    source_writer = "public.koinon_publish_source_originals(text,jsonb,text,text,integer,text,integer)"
    if connection.execute("SELECT to_regprocedure(%s)", (source_writer,)).fetchone()[0]:
        for function in (source_writer, "public." + recorded_part_reader):
            if not check:
                connection.execute(sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM PUBLIC").format(sql.SQL(function)))
            if connection.execute(
                "SELECT has_function_privilege('public',%s,'EXECUTE')", (function,)
            ).fetchone()[0]:
                raise RuntimeError("Original source evidence functions must be private")
        for name in ("memory_source_originals", "part_targets", "native_targets"):
            verify_private_predicate_table(connection, role, "koinon_recorded." + name)
    for signature in functions:
        actual = connection.execute(
            "SELECT has_function_privilege(%s,%s,'EXECUTE')",
            (role, "public." + signature),
        ).fetchone()[0]
        if actual != (signature in allowed):
            raise RuntimeError(
                "Proof entrypoint privileges do not match the configured process"
            )
    for table in tables:
        for privilege in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "TRIGGER"):
            if connection.execute(
                "SELECT has_table_privilege(%s,%s,%s)",
                (role, "public." + table, privilege),
            ).fetchone()[0]:
                raise RuntimeError("Proof process has direct table mutation privileges")
        if connection.execute(
            "SELECT EXISTS(SELECT FROM information_schema.columns WHERE table_schema='public' AND "
            "table_name=%s AND "
            "(has_column_privilege(%s,table_schema||'.'||table_name,column_name,'INSERT') OR "
            "has_column_privilege(%s,table_schema||'.'||table_name,column_name,'UPDATE')))",
            (table, role, role),
        ).fetchone()[0]:
            raise RuntimeError("Proof process has direct column mutation privileges")


def verify_private_predicate_table(connection, role, relation):
    exposed = connection.execute(
        "SELECT has_table_privilege(%s,%s,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') "
        "OR has_any_column_privilege(%s,%s,'SELECT,INSERT,UPDATE,REFERENCES')",
        (role, relation, role, relation),
    ).fetchone()[0]
    if exposed:
        raise RuntimeError(
            "Original source evidence requires a function grant without direct table access"
        )


def grant_canon_predicate_role(connection, role, *, kind, check=False):
    """Only the explicit original publisher may capture. Ordinary Canon reads use comparison."""
    if kind not in {"publisher", "maintenance", "reader", "none"}:
        raise ValueError("Unknown native predicate process kind")
    functions = tuple(
        f"public.canon_{action}_recorded_predicates(text,text,jsonb)"
        for action in ("capture", "compare")
    )
    functions += (
        "public.canon_recorded_installation()",
        "public.canon_recorded_part_state(text,text,text,text,text,text)",
    )
    existing = [
        bool(connection.execute("SELECT to_regprocedure(%s)", (f,)).fetchone()[0])
        for f in functions
    ]
    if not any(existing):
        return
    if not all(existing):
        raise RuntimeError("Incomplete Canon original source migration")
    if kind != "none":
        isolated = connection.execute(
            "SELECT rolcanlogin AND NOT (rolsuper OR rolinherit OR rolbypassrls OR rolcreaterole "
            "OR rolcreatedb OR rolreplication) AND NOT EXISTS (SELECT FROM pg_auth_members m "
            "WHERE m.roleid=r.oid OR m.member=r.oid) FROM pg_roles r WHERE r.rolname=%s",
            (role,),
        ).fetchone()
        if isolated != (True,):
            raise RuntimeError(
                "Recorded Canon predicates require an isolated process role"
            )
    grants = [kind in {"publisher", "maintenance"}, kind != "none", kind == "reader", kind == "reader"]
    for additions in (
        ("public.canon_lock_recorded_part(text,text,text,uuid,bigint,bigint)",),
        (
            "public.koinon_recorded_part_authority(text,text,text,text)",
            "public.koinon_hold_recorded_part_authority(text,text,text,text)",
        ),
    ):
        present = [connection.execute("SELECT to_regprocedure(%s)", (f,)).fetchone()[0] for f in additions]
        if any(present) and not all(present):
            raise RuntimeError("Incomplete historical part authorization boundary")
        if all(present):
            functions += additions
            grants.extend([kind == "reader"] * len(additions))
    for signature, allowed in zip(functions, grants, strict=True):
        name, target = sql.SQL(signature), sql.Identifier(role)
        if not check:
            connection.execute(
                sql.SQL("REVOKE EXECUTE ON FUNCTION {} FROM PUBLIC, {}").format(
                    name, target
                )
            )
            if allowed:
                connection.execute(
                    sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(name, target)
                )
        public, granted = connection.execute(
            "SELECT has_function_privilege('public',%s,'EXECUTE'),has_function_privilege(%s,%s,'EXECUTE')",
            (signature, role, signature),
        ).fetchone()
        if public or granted != allowed:
            raise RuntimeError(
                "Recorded Canon predicate grants differ from the configured process"
            )
    for name in ("document_predicates", "document_content_epochs", "predicate_store"):
        verify_private_predicate_table(connection, role, "canon_revision." + name)
    if connection.execute("SELECT to_regclass('koinon_recorded.native_targets')").fetchone()[0]:
        for name in ("memory_source_originals", "part_targets", "native_targets"):
            verify_private_predicate_table(connection, role, "koinon_recorded." + name)
        if connection.execute("SELECT to_regclass('koinon_recorded.authority_epochs')").fetchone()[0]:
            verify_private_predicate_table(connection, role, "koinon_recorded.authority_epochs")


def register_colocated_canon(admin, native, *, check):
    """Pin the connection named canon only when both configured endpoints attest the same installation."""
    with psycopg.connect(
        admin.set(drivername="postgresql").render_as_string(hide_password=False)
    ) as primary:
        installed = primary.execute(
            "SELECT to_regclass('koinon_recorded.native_targets'),"
            "to_regprocedure('public.canon_recorded_installation()')"
        ).fetchone()
        if not all(installed):
            return
        local = primary.execute(
            "SELECT public.canon_recorded_installation()"
        ).fetchone()[0]
        with psycopg.connect(
            native.set(drivername="postgresql").render_as_string(hide_password=False)
        ) as canon:
            remote = canon.execute(
                "SELECT public.canon_recorded_installation()"
            ).fetchone()[0]
        if not local or local != remote:
            raise RuntimeError(
                "The configured Canon connection differs from the local recorded target"
            )
        if not check:
            primary.execute(
                "INSERT INTO koinon_recorded.native_targets VALUES('canon',%s) ON CONFLICT DO NOTHING",
                (remote,),
            )
        registered = primary.execute(
            "SELECT installation FROM koinon_recorded.native_targets WHERE logical_name='canon'"
        ).fetchone()
        if registered != (remote,):
            raise RuntimeError(
                "The recorded Canon target registration differs from the configured installation"
            )


def grant_source_structure_role(connection, role, *, worker=False, check=False):
    """Apply the exact structural interface to an existing isolated process role."""
    from koinon.integrations.content_sources.structure_publication_guards import (
        ALL_SIGNATURES,
        ENTRYPOINTS,
        READ_ENTRYPOINTS,
        TABLE,
    )

    flags = connection.execute(
        "SELECT rolcanlogin,rolsuper,rolinherit,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls "
        "FROM pg_roles WHERE rolname=%s",
        (role,),
    ).fetchone()
    membership = connection.execute(
        "SELECT EXISTS(SELECT FROM pg_auth_members WHERE roleid=(SELECT oid FROM pg_roles WHERE rolname=%s) "
        "OR member=(SELECT oid FROM pg_roles WHERE rolname=%s))",
        (role, role),
    ).fetchone()[0]
    if flags != (True, False, False, False, False, False, False) or membership:
        raise ValueError("Structural source process requires an isolated ordinary LOGIN NOINHERIT role")
    if check:
        _grant_adoption_reader(connection, role, check=True)
    allowed = set(READ_ENTRYPOINTS) | (set(ENTRYPOINTS) if worker else set())
    target = sql.Identifier(role)
    if not check:
        grant_table(connection, TABLE, role)
        connection.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(target))
        for signature in ALL_SIGNATURES:
            connection.execute(
                sql.SQL("REVOKE ALL ON FUNCTION public.{} FROM {}").format(sql.SQL(signature), target)
            )
            if signature in allowed:
                connection.execute(
                    sql.SQL("GRANT EXECUTE ON FUNCTION public.{} TO {}").format(sql.SQL(signature), target)
                )
    for signature in ALL_SIGNATURES:
        actual = connection.execute(
            "SELECT has_function_privilege(%s,%s,'EXECUTE')",
            (role, "public." + signature),
        ).fetchone()[0]
        if actual != (signature in allowed):
            raise ValueError("Structural source entrypoint privileges do not match the configured process")
    for privilege in (
        "INSERT",
        "UPDATE",
        "DELETE",
        "TRUNCATE",
        "TRIGGER",
        "REFERENCES",
    ):
        if connection.execute(
            "SELECT has_table_privilege(%s,%s,%s)", (role, "public." + TABLE, privilege)
        ).fetchone()[0]:
            raise ValueError("Structural proof table mutation must remain private")
    if connection.execute(
        "SELECT EXISTS(SELECT FROM information_schema.columns WHERE table_schema='public' "
        "AND table_name=%s AND (has_column_privilege(%s,table_schema||'.'||table_name,column_name,'INSERT') "
        "OR has_column_privilege(%s,table_schema||'.'||table_name,column_name,'UPDATE') "
        "OR has_column_privilege(%s,table_schema||'.'||table_name,column_name,'REFERENCES')))",
        (TABLE, role, role, role),
    ).fetchone()[0]:
        raise ValueError("Structural proof column mutation must remain private")


# No wildcard or default privileges. New migrations must opt a table or column into this boundary.
_EXECUTOR_READ = (
    "koinon_bulk_uploads",
    "koinon_bulk_upload_states",
    "koinon_bulk_recoveries",
    "koinon_identity_grants",
    "koinon_organization_knowledge_settings",
    "koinon_content_folder_bindings",
    "koinon_content_file_processing_resolutions",
    "koinon_content_imported_assets",
    "koinon_content_policies",
    "koinon_content_sync_states",
    "koinon_content_folder_publications",
    "koinon_content_sync_observations",
    "koinon_content_reader_sets",
    "koinon_content_reader_selections",
)
_EXECUTOR_INSERT = (
    "lattice_catalog",
    "lattice_domain_bindings",
    "lattice_audit",
    "koinon_bulk_table_reservations",
    "koinon_query_batch_references",
    "koinon_content_publication_baselines",
    "koinon_content_publication_targets",
    "koinon_content_original_reservations",
    "koinon_content_original_versions",
    "koinon_content_imported_versions",
)
_EXECUTOR_SELECT_COLUMNS = {
    _FEED_RESOLUTIONS: _FEED_PUBLICATION_COLUMNS,
    "koinon_knowledge_indexes": ("id", "tenant_id", "domain", "native_workspace_id", "status"),
    "koinon_content_connections": (
        "id", "tenant_id", "owner", "provider", "external_subject", "external_tenant",
        "issuer", "scopes", "config_fingerprint", "status", "refresh_operation", "revision",
    ),
    "koinon_curated_catalog_state": (
        "item_id",
        "serving_version_id",
        "head_version_id",
        "tenant_id",
    ),
    "koinon_identity_providers": (
        "canonical_issuer",
        "id",
        "name",
        "policy_revision",
        "status",
        "tenant_id",
    ),
    "koinon_identity_mappings": (
        "enabled",
        "id",
        "provider_id",
        "revision",
        "role",
        "tenant_id",
        "workspace_id",
    ),
}
_EXECUTOR_UPDATE = {
    "lattice_jobs": (
        "status",
        "progress",
        "result",
        "error",
        "worker_id",
        "lease_until",
    ),
    "lattice_catalog": ("status", "updated_by", "updated_at", "metadata_json"),
    "koinon_bulk_batches": ("revision",),
    "koinon_bulk_items": (
        "status",
        "error_code",
        "native_workspace_id",
        "native_id",
        "receipt_json",
    ),
    "koinon_query_batches": ("revision",),
    "koinon_query_batch_items": ("status", "error_code", "native_commit_json"),
    "koinon_content_imports": ("receipt_json", "committed_at"),
    "koinon_content_objects": (
        "state",
        "published_native_version_id",
        "published_sha256",
        "published_local_revision",
        "updated_at",
    ),
    "koinon_content_publication_baselines": ("descriptor_json", "acknowledgement_json"),
    "koinon_content_sync_work": ("status", "error_code"),
}
_EXECUTOR_LOCK_ONLY = (
    "lattice_tenants",
    "lattice_memberships",
    "koinon_personal_tokens",
    "koinon_providers",
    "koinon_knowledge_connections",
    "lattice_domain_bindings",
    "koinon_content_connections",
    "koinon_content_mappings",
    "koinon_content_sync_runs",
)
_EXECUTOR_PUBLICATION = (
    "koinon_open_source_publication(text,jsonb)",
    "koinon_publication_current(text,text)",
)

_SOURCE_CREDENTIAL_PRESENT = "public.koinon_source_credential_present(text,text,text)"


def grant_source_credential_presence(connection, role, *, check=False):
    if not check:
        connection.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
            sql.SQL(_SOURCE_CREDENTIAL_PRESENT), sql.Identifier(role)
        ))
    actual = connection.execute(
        "SELECT has_function_privilege(%s,%s,'EXECUTE'),has_function_privilege('public',%s,'EXECUTE')",
        (role, _SOURCE_CREDENTIAL_PRESENT, _SOURCE_CREDENTIAL_PRESENT),
    ).fetchone()
    if actual != (True, False):
        raise RuntimeError("Scoped source credential presence requires an explicit process grant")


def grant_claimed_executor_role(connection, role, *, check=False):
    """Provision the ordinary file/query executor for already-admitted work."""
    grant_release_proof_role(connection, role, kind="executor", check=check)
    grant_canon_predicate_role(connection, role, kind="none", check=check)
    grant_source_structure_role(connection, role, check=check)
    grant_source_credential_presence(connection, role, check=check)
    witness = "public.koinon_claimed_embedding_conflict(text,text,integer,text,text,text[],text)"
    if not check:
        connection.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
            sql.SQL(witness), sql.Identifier(role)
        ))
    if connection.execute(
        "SELECT has_function_privilege(%s,%s,'EXECUTE'),has_function_privilege('public',%s,'EXECUTE')",
        (role, witness, witness),
    ).fetchone() != (True, False):
        raise RuntimeError("Claimed embedding history requires an isolated executor grant")
    target = sql.Identifier(role)
    tables = sorted(
        set(_EXECUTOR_READ)
        | set(_EXECUTOR_INSERT)
        | set(_EXECUTOR_UPDATE)
        | set(_EXECUTOR_LOCK_ONLY)
        | set(_EXECUTOR_SELECT_COLUMNS)
    )
    # Migration 0098 introduces the resolution index.
    if not connection.execute("SELECT to_regclass(%s)", ("public." + _FEED_RESOLUTIONS,)).fetchone()[0]:
        tables.remove(_FEED_RESOLUTIONS)
    for name in tables:
        relation = sql.Identifier("public", name)
        updates = (
            ("executor_row_lock",)
            if name in _EXECUTOR_LOCK_ONLY
            else _EXECUTOR_UPDATE.get(name, ())
        )
        privileges = ("INSERT",) if name == "lattice_audit" else ("SELECT",)
        if name in _EXECUTOR_SELECT_COLUMNS:
            privileges = ()
        if name in _EXECUTOR_INSERT and name != "lattice_audit":
            privileges += ("INSERT",)
        if not check:
            _clear_folder_table(connection, name, role, clear_public=False)
            if privileges:
                connection.execute(
                    sql.SQL("GRANT {} ON {} TO {}").format(
                        sql.SQL(",").join(sql.SQL(p) for p in privileges),
                        relation,
                        target,
                    )
                )
            for action, allowed in (
                ("SELECT", _EXECUTOR_SELECT_COLUMNS.get(name)),
                ("UPDATE", updates),
            ):
                if allowed:
                    connection.execute(
                        sql.SQL("GRANT {} ({}) ON {} TO {}").format(
                            sql.SQL(action),
                            sql.SQL(",").join(map(sql.Identifier, allowed)),
                            relation,
                            target,
                        )
                    )
        qualified = "public." + name
        actual = connection.execute(
            "SELECT privilege FROM unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE',"
            "'REFERENCES','TRIGGER']) privilege WHERE has_table_privilege(%s,%s,privilege)",
            (role, qualified),
        ).fetchall()
        if {p for (p,) in actual} != set(privileges):
            raise RuntimeError(f"Executor table privileges differ on {name}")
        columns = connection.execute(
            "SELECT privilege,a.attname FROM pg_attribute a CROSS JOIN "
            "unnest(ARRAY['SELECT','INSERT','UPDATE','REFERENCES']) privilege "
            "WHERE a.attrelid=%s::regclass AND a.attnum>0 AND NOT a.attisdropped "
            "AND has_column_privilege(%s,a.attrelid,a.attnum,privilege)",
            (qualified, role),
        ).fetchall()
        for action, allowed in (
            ("SELECT", _EXECUTOR_SELECT_COLUMNS.get(name, ())),
            ("UPDATE", updates),
            ("INSERT", ()),
            ("REFERENCES", ()),
        ):
            if action not in privileges and {
                c for priv, c in columns if priv == action
            } != set(allowed):
                raise RuntimeError(
                    f"Executor {action.lower()} columns differ on {name}"
                )
    for signature in _EXECUTOR_PUBLICATION:
        if not check:
            connection.execute(
                sql.SQL("GRANT EXECUTE ON FUNCTION public.{} TO {}").format(
                    sql.SQL(signature), target
                )
            )
        if not connection.execute(
            "SELECT has_function_privilege(%s,%s,'EXECUTE')",
            (role, "public." + signature),
        ).fetchone()[0]:
            raise RuntimeError("Executor lacks the source publication fence")
    if connection.execute(
        "SELECT has_schema_privilege(%s,'public','CREATE') "
        "OR has_database_privilege(%s,current_database(),'CREATE')",
        (role, role),
    ).fetchone()[0]:
        raise RuntimeError("Executor must not own schema creation privileges")
    additional = connection.execute(
        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f') "
        "AND c.relname ~ '^(koinon|lattice|pyfly|firefly|canon|flyquery)_' "
        "AND NOT c.relname=ANY(%s) AND (has_any_column_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') "
        "OR has_table_privilege(%s,c.oid,'DELETE,TRUNCATE,TRIGGER')) LIMIT 1",
        (tables + ["koinon_content_structure_publications"], role, role),
    ).fetchone()
    if additional:
        raise RuntimeError(f"Executor has unexpected access to {additional[0]}")


def proof_process_urls(publisher_role, maintenance_role):
    """Use only explicitly supplied private process credentials, never API credentials."""
    publisher = os.environ.get("KOINON_ANSWER_PUBLISHER_DATABASE_URL")
    maintenance = os.environ.get("KOINON_ANSWER_MAINTENANCE_DATABASE_URL")
    if bool(publisher) != bool(maintenance):
        raise ValueError("Configure both answer publisher and maintenance database URLs")
    if not publisher:
        return [], publisher_role, maintenance_role
    try:
        urls = [make_url(publisher), make_url(maintenance)]
    except Exception:
        raise ValueError("Invalid answer proof process connection configuration") from None
    if (
        publisher_role
        and publisher_role != urls[0].username
        or maintenance_role
        and maintenance_role != urls[1].username
    ):
        raise ValueError("Configured answer proof role identity differs from its URL")
    if any(url.get_backend_name() != "postgresql" for url in urls):
        raise ValueError("Answer proof processes require PostgreSQL")
    return (
        [(urls[0], False, ROLES[0][2]), (urls[1], False, ())],
        urls[0].username,
        urls[1].username,
    )


# Object names and function signatures are fixed by the three migration histories.
_NATIVE_ACK_TRIGGER = "public.koinon_hold_claimed_native_publication()"
_NATIVE_ACK_COLUMNS = {
    "primary": {
        "public.koinon_content_publication_baselines":
            "attempt_id evidence_version processing_resolution_id tenant_id descriptor_sha256 resolution_sha256",
        "public.koinon_content_imports": "id tenant_id source_id content_operation_id intake_item_id",
    },
    "canon": {
        "public.koinon_content_file_processing_resolutions":
            "id tenant_id resolution_sha256 resolved_mode remote_version processing_revision",
        "public.canon_source_versions": "id tenant_id workspace_id source_id artifact_id logical_key operation_id",
        "public.canon_source_artifacts": "id tenant_id workspace_id source_id object_key sha256 bytes",
        "public.canon_source_extractions": "id tenant_id workspace_id source_id version_id purpose projection",
    },
    "structured": {
        "public.flyquery_bulk_operations": "id tenant_id workspace_id dataset_id file_id "
            "catalog_file_version_id receipt_json status",
    },
}
_NATIVE_ACK_DOMAINS = {
    "canon": ("source_roots", "promotions", "hold_promotion(text,text,text,text,text,text,text,text)"),
    "structured": ("dataset_roots", "publications", "hold_publication(text,uuid,uuid,uuid,uuid,text,text,jsonb)"),
}


def _check_private_table_grants(connection, role, allowed, *, label):
    """Reject direct or public privileges beyond those the publication verifier needs."""
    for relation, permissions in allowed.items():
        grants = connection.execute(
            "SELECT g.privilege_type, g.is_grantable, entries.attname "
            "FROM pg_catalog.pg_class c CROSS JOIN LATERAL ("
            " SELECT NULL::name AS attname, c.relacl AS acl UNION ALL "
            " SELECT a.attname, a.attacl FROM pg_catalog.pg_attribute a "
            " WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped"
            ") entries CROSS JOIN LATERAL pg_catalog.aclexplode(entries.acl) g "
            "WHERE c.oid=pg_catalog.to_regclass(%s) AND g.grantee IN "
            "(0, (SELECT oid FROM pg_catalog.pg_roles WHERE rolname=%s))",
            (relation, role),
        )
        for action, grantable, column in grants:
            if grantable or ((action, None) not in permissions and (action, column) not in permissions):
                raise RuntimeError(f"Excess {label} {action} privilege on {relation}")


def provision_native_acknowledgement(connection, role, *, domains=("canon", "structured"), check=False):
    """Give the trigger an isolated owner that can verify and hold exactly one native publication."""
    if not domains or set(domains) - _NATIVE_ACK_DOMAINS.keys():
        raise ValueError("Unknown native acknowledgement domain")
    target = sql.Identifier(role)
    if not check and not connection.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone():
        connection.execute(sql.SQL("CREATE ROLE {} NOLOGIN NOINHERIT").format(target))
    eligible = connection.execute(
        "SELECT NOT (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)"
        " AND NOT EXISTS (SELECT FROM pg_auth_members WHERE roleid=r.oid OR member=r.oid)"
        " AND NOT EXISTS (SELECT FROM pg_database WHERE datdba=r.oid)"
        " AND NOT EXISTS (SELECT FROM pg_namespace WHERE nspowner=r.oid)"
        " AND NOT EXISTS (SELECT FROM pg_class WHERE relowner=r.oid)"
        " FROM pg_roles r WHERE rolname=%s", (role,),
    ).fetchone()
    if eligible != (True,):
        raise RuntimeError("Native acknowledgement requires an isolated non-login owner without memberships")

    allowed_table_grants = {}

    def privilege(kind, name, permission, columns=()):
        if kind == "TABLE":
            allowed_table_grants.setdefault(name, set()).update(
                (permission, column) for column in columns or (None,)
            )
        predicate = "column" if columns else kind.lower()
        for column in columns or (None,):
            args = (role, name, column, permission) if column else (role, name, permission)
            placeholders = sql.SQL(",").join(sql.Placeholder() for _ in args)
            query = sql.SQL("SELECT pg_catalog.has_{}_privilege({})").format(sql.SQL(predicate), placeholders)
            if not connection.execute(query, args).fetchone()[0]:
                if check:
                    raise RuntimeError(f"Missing native acknowledgement {permission} privilege on {name}")
                clause = sql.SQL(permission)
                if columns:
                    clause += sql.SQL(" ({})").format(sql.SQL(",").join(map(sql.Identifier, columns)))
                connection.execute(sql.SQL("GRANT {} ON {} {} TO {}").format(
                    clause, sql.SQL(kind), sql.SQL(name), target,
                ))
                break

    privilege("SCHEMA", "public", "USAGE")
    for domain in ("primary", *domains):
        for relation, columns in _NATIVE_ACK_COLUMNS[domain].items():
            privilege("TABLE", relation, "SELECT", columns.split())
    for domain in domains:
        roots, proofs, hold = _NATIVE_ACK_DOMAINS[domain]
        schema = domain + "_revision"
        privilege("SCHEMA", schema, "USAGE")
        privilege("FUNCTION", schema + "." + hold, "EXECUTE")
        privilege("TABLE", schema + ".writer_policy", "SELECT", ["epoch"])
        privilege("TABLE", schema + "." + proofs, "SELECT")
        privilege("TABLE", schema + "." + roots, "SELECT")
        privilege("TABLE", schema + "." + roots, "UPDATE", ["revision"])
        if domain == "canon":
            projected_hold = (
                "canon_revision.hold_acknowledged_projection("
                "text,text,text,text,text,text,text,text,text,text,integer)"
            )
            privilege("FUNCTION", projected_hold, "EXECUTE")
            if connection.execute(
                "SELECT has_function_privilege('public',%s,'EXECUTE') OR "
                "has_function_privilege(%s,%s,'EXECUTE WITH GRANT OPTION')",
                (projected_hold, role, projected_hold),
            ).fetchone()[0]:
                raise RuntimeError("Native projection acknowledgement must be private and nondelegable")
            for table in ("projection_routes", "projection_targets", "projection_readers",
                          "projection_recovery_history"):
                allowed_table_grants[schema + "." + table] = set()
            if connection.execute(
                "SELECT has_function_privilege(%s,'public.canon_projection_lookup(text,text,text)','EXECUTE')",
                (role,),
            ).fetchone()[0]:
                raise RuntimeError("Native acknowledgement cannot read projection replay payloads")
            for clock, columns in (
                ("vector_scopes", ["tenant_id", "workspace_id", "active_set_id", "revision"]),
                ("vector_sources", ["tenant_id", "workspace_id", "set_id", "source_id", "revision"]),
            ):
                relation = f"{schema}.{clock}"
                privilege("TABLE", relation, "SELECT", columns)
                privilege("TABLE", relation, "UPDATE", ["revision"])
    _check_private_table_grants(connection, role, allowed_table_grants, label="native acknowledgement")
    if "structured" in domains:
        privilege("FUNCTION", "public.koinon_json_sha256(jsonb)", "EXECUTE")
    if not check:
        connection.execute(sql.SQL("REVOKE ALL ON FUNCTION {} FROM PUBLIC").format(sql.SQL(_NATIVE_ACK_TRIGGER)))
        connection.execute(sql.SQL("ALTER FUNCTION {} OWNER TO {}").format(sql.SQL(_NATIVE_ACK_TRIGGER), target))
    valid = connection.execute(
        "SELECT pg_get_userbyid(p.proowner)=%s AND p.prosecdef AND NOT EXISTS "
        "(SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a "
        "WHERE a.grantee<>p.proowner AND a.privilege_type='EXECUTE') "
        "FROM pg_proc p WHERE p.oid=to_regprocedure(%s)", (role, _NATIVE_ACK_TRIGGER),
    ).fetchone()
    if valid != (True,):
        raise RuntimeError("Native acknowledgement trigger ownership or execute privileges differ")
    if connection.execute("SELECT to_regprocedure(%s)", (_FOLDER_EPOCHS,)).fetchone()[0]:
        if not check:
            connection.execute(sql.SQL("REVOKE ALL ON FUNCTION {} FROM PUBLIC").format(sql.SQL(_FOLDER_EPOCHS)))
            connection.execute(sql.SQL("ALTER FUNCTION {} OWNER TO {}").format(sql.SQL(_FOLDER_EPOCHS), target))
        epoch_owner = connection.execute(
            "SELECT pg_get_userbyid(p.proowner)=%s AND p.prosecdef "
            "AND NOT has_function_privilege('public',p.oid,'EXECUTE') FROM pg_proc p "
            "WHERE p.oid=to_regprocedure(%s)", (role, _FOLDER_EPOCHS),
        ).fetchone()
        if epoch_owner != (True,):
            raise RuntimeError("Folder epoch inspection requires the isolated native acknowledgement owner")



def provision_chroma_projection(connection, role, *, check=False):
    """Permit Canon's scoped journal operations while keeping its private tables operator-owned."""
    for table in ("projection_routes", "projection_targets", "projection_readers", "projection_recovery_history"):
        relation = "canon_revision." + table
        direct_access = connection.execute(
            "SELECT has_table_privilege(%s, %s, 'DELETE,TRUNCATE,TRIGGER,MAINTAIN') OR "
            "has_any_column_privilege(%s, %s, 'SELECT,INSERT,UPDATE,REFERENCES')",
            (role, relation, role, relation),
        ).fetchone()[0]
        if direct_access:
            raise RuntimeError(f"The Canon runtime has direct access to {relation}")

    for operation in (
        "prepare(jsonb,text)", "lookup(text,text,text)", "claim(jsonb,integer)",
        "fail(jsonb,bigint,integer)", "begin(jsonb,bigint)", "ready(jsonb)",
        "activate(jsonb,bigint,text,integer)", "invalidate(jsonb)", "pin(text,text,text[],bigint,text,integer)",
        "pin_valid(text,text,uuid)", "release(text,text,uuid)",
    ):
        signature = "public.canon_projection_" + operation
        if not check:
            connection.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                sql.SQL(signature), sql.Identifier(role)
            ))
        public, allowed, grantable = connection.execute(
            "SELECT has_function_privilege('public', %s, 'EXECUTE'), "
            "has_function_privilege(%s, %s, 'EXECUTE'), "
            "has_function_privilege(%s, %s, 'EXECUTE WITH GRANT OPTION')",
            (signature, role, signature, role, signature),
        ).fetchone()
        if public or not allowed or grantable:
            raise RuntimeError(f"Expected private, nondelegable Canon runtime access to {signature}")


_INTAKE_ADMISSION = ("intake_capacity.usage(text,text)", "intake_capacity.charge_batch(text,text)")
_INTAKE_SETTLEMENT = "intake_capacity.settle_source_batch(text,text,text,text)"
_INTAKE_INSPECTION = "intake_capacity.inspect_usage(text)"
_INTAKE_CONFIGURATION = "intake_capacity.configure_retained_item_limit(bigint,text)"


def provision_intake_capacity(connection, primary, publisher, executor, *, configured_roles, check=False):
    """Install the writer interfaces and reject all other non-owner capacity grants."""
    access = {r: (*_INTAKE_ADMISSION, _INTAKE_SETTLEMENT) for r in (primary, publisher) if r}
    if executor:
        access[executor] = (_INTAKE_SETTLEMENT,)
    # Resolve signatures as the administrator. OIDs stay unambiguous for any search_path.
    functions_by_name = dict(connection.execute(
        "SELECT signature,signature::regprocedure::oid::text FROM unnest(%s::text[]) signature",
        ([*_INTAKE_ADMISSION, _INTAKE_SETTLEMENT, _INTAKE_INSPECTION, _INTAKE_CONFIGURATION],),
    ))
    expected = set()
    for role, functions in access.items():
        target = sql.Identifier(role)
        if not check:
            connection.execute(sql.SQL("GRANT USAGE ON SCHEMA intake_capacity TO {}").format(target))
        expected.add(("schema", "intake_capacity", role, "USAGE", False))
        for signature in functions:
            if not check:
                connection.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                    sql.SQL(signature), target
                ))
            expected.add(("function", functions_by_name[signature], role, "EXECUTE", False))

    # Include every grantee (including PUBLIC), internal proof helpers, and column grants.
    grants = connection.execute("""
        WITH objects(kind, object_name, owner, acl) AS (
            SELECT 'schema', nspname::text, nspowner, nspacl FROM pg_namespace
                WHERE oid='intake_capacity'::regnamespace
            UNION ALL SELECT 'function', p.oid::text, p.proowner,
                coalesce(p.proacl, acldefault('f',p.proowner)) FROM pg_proc p
                WHERE p.pronamespace='intake_capacity'::regnamespace
            UNION ALL SELECT 'table', relname::text, relowner, relacl FROM pg_class
                WHERE relnamespace='intake_capacity'::regnamespace
            UNION ALL SELECT 'column', c.relname || '.' || a.attname, c.relowner, a.attacl
                FROM pg_class c JOIN pg_attribute a ON a.attrelid=c.oid
                WHERE c.relnamespace='intake_capacity'::regnamespace AND a.attnum>0 AND NOT a.attisdropped
        )
        SELECT kind, object_name, pg_get_userbyid(grantee), privilege_type, is_grantable
        FROM objects CROSS JOIN LATERAL aclexplode(acl)
        WHERE grantee<>owner
    """).fetchall()
    if set(grants) != expected:
        raise RuntimeError("Intake capacity privileges differ from the configured writer interfaces")
    ownership = connection.execute("""
        WITH owners(owner) AS (
            SELECT nspowner FROM pg_namespace WHERE oid='intake_capacity'::regnamespace
            UNION SELECT proowner FROM pg_proc WHERE pronamespace='intake_capacity'::regnamespace
            UNION SELECT relowner FROM pg_class WHERE relnamespace='intake_capacity'::regnamespace
        ) SELECT bool_and(owner=(SELECT oid FROM pg_roles WHERE rolname=current_user)) FROM owners
    """).fetchone()[0]
    if not ownership:
        raise RuntimeError("Intake capacity objects must belong to the migration administrator")
    # Membership can convey private rights without changing any object ACL. Include
    # SET ROLE paths as well as inherited rights, including the built-in data roles.
    memberships = connection.execute("""
        SELECT member.rolname, authority.rolname
        FROM pg_roles member CROSS JOIN pg_roles authority
        WHERE member.rolname=ANY(%s) AND (authority.rolname=ANY(%s) OR authority.rolname=current_user)
          AND member.oid<>authority.oid
          AND (pg_has_role(member.oid,authority.oid,'USAGE') OR pg_has_role(member.oid,authority.oid,'SET'))
    """, (list(configured_roles), [*access, "pg_read_all_data", "pg_write_all_data"])).fetchall()
    for member, authority in memberships:
        if authority not in access or not set(access[authority]).issubset(access.get(member, ())):
            raise RuntimeError("Intake capacity privileges exceed the configured role through membership")


def intake_capacity_admin(*, tenant=None, limit=None, reason=None):
    """Inspect retained usage or atomically update and read back the installed item limit."""
    admin = make_url(os.environ["KOINON_MIGRATION_DATABASE_URL"]).set(drivername="postgresql")
    with psycopg.connect(admin.render_as_string(hide_password=False)) as connection:
        if tenant is not None:
            with connection.cursor(row_factory=psycopg.rows.dict_row) as cursor:
                row = cursor.execute("SELECT * FROM intake_capacity.inspect_usage(%s)", (tenant,)).fetchone()
                if row is None:
                    raise RuntimeError("Intake capacity policy is missing")
                return {"tenant": tenant, **row}
        previous = connection.execute(
            "SELECT intake_capacity.configure_retained_item_limit(%s,%s)", (limit, reason)
        ).fetchone()[0]
        installed = connection.execute(
            "SELECT retained_item_limit FROM intake_capacity.policy WHERE singleton"
        ).fetchone()
        if installed != (limit,):
            raise RuntimeError("Intake capacity policy readback differs")
        return {"previous_limit": previous, "retained_item_limit": installed[0]}


def provision(
    *,
    grants=False,
    check=False,
    contacts_operator_role=None,
    answer_publisher_role=None,
    answer_maintenance_role=None,
    claimed_executor_role=None,
    folder_verifier_role=None,
    folder_verifier_canon_role=None,
    provider_observation_role=None,
    disable_folder_corporate_identity=False,
    native_ack_role=None,
    chroma_projection=False,
):
    if disable_folder_corporate_identity and not (grants or check):
        raise ValueError("Use --grant or --check to configure folder corporate identity")
    if chroma_projection and not (grants or check):
        raise ValueError("Use --grant or --check with --chroma-projection")
    admin = make_url(os.environ["KOINON_MIGRATION_DATABASE_URL"])
    urls = [(make_url(os.environ[key]), bypass, prefixes) for key, bypass, prefixes in ROLES]
    process_urls, answer_publisher_role, answer_maintenance_role = proof_process_urls(
        answer_publisher_role, answer_maintenance_role
    )
    executor_uri = os.environ.get("KOINON_CLAIMED_DATABASE_URL")
    executor_name = os.environ.get("KOINON_CLAIMED_DATABASE_ROLE")
    if claimed_executor_role and executor_name and claimed_executor_role != executor_name:
        raise ValueError("Configured executor role names must agree")
    claimed_executor_role = claimed_executor_role or executor_name
    if claimed_executor_role and len(claimed_executor_role.encode()) > 63:
        raise ValueError("The executor role must fit a PostgreSQL identifier")
    if executor_uri:
        claimed_executor_role = claimed_executor_role or "koinon_bulk_executor"
        try:
            executor = make_url(executor_uri)
        except Exception:
            raise ValueError("Invalid claimed executor connection configuration") from None
        if executor.get_backend_name() != "postgresql" or executor.username != claimed_executor_role:
            raise ValueError("Claimed executor requires its configured PostgreSQL login")
        process_urls.append((executor, False, ()))
    folder_verifier_role, verifier_url = _folder_verifier_process(
        "KOINON_FOLDER_VERIFIER_DATABASE", "koinon_folder_verifier", folder_verifier_role
    )
    folder_verifier_canon_role, verifier_canon_url = _folder_verifier_process(
        "KOINON_FOLDER_VERIFIER_CANON_DATABASE", "koinon_folder_verifier_canon", folder_verifier_canon_role
    )
    provider_observation_role, observer_url = _folder_verifier_process(
        "KOINON_PROVIDER_OBSERVATION_DATABASE", "koinon_provider_observer", provider_observation_role
    )
    for configured_url in (verifier_url, verifier_canon_url, observer_url):
        if configured_url:
            process_urls.append((configured_url, False, ()))
    if len({url.username for url, _, _ in urls}) != len(urls):
        raise ValueError("Each runtime/control datasource requires a distinct role")
    if contacts_operator_role and contacts_operator_role in {url.username for url, _, _ in urls}:
        raise ValueError("The contact operator must be distinct from every runtime/control role")
    proof_roles = [role for role in (answer_publisher_role, answer_maintenance_role) if role]
    reserved = [url.username for url, _, _ in urls] + [admin.username, *proof_roles]
    reserved.extend(role for role in (
        contacts_operator_role, claimed_executor_role, folder_verifier_role,
        folder_verifier_canon_role, provider_observation_role,
    ) if role)
    if len(set(reserved)) != len(reserved):
        raise ValueError("Runtime, executor, proof, operator and migration roles must be distinct")
    urls.extend(process_urls)
    other_roles = set(reserved)
    if native_ack_role and native_ack_role in other_roles:
        raise ValueError("Native acknowledgement owner must be distinct from every configured role")
    for url, _, _ in urls:
        if not url.username or not url.password or url.username == admin.username:
            raise ValueError("Configure distinct runtime credentials separately from migration credentials")
        if (
            (url.host, url.port, url.database) != (admin.host, admin.port, admin.database)
            or any(url.query.get(key) != admin.query.get(key) for key in ("host", "hostaddr", "port", "service"))
        ):
            raise ValueError("This bootstrap targets one explicit application database")
    with psycopg.connect(
        admin.set(drivername="postgresql").render_as_string(hide_password=False)
    ) as connection:
        if native_ack_role:
            if not (grants or check):
                raise ValueError("Use --grant or --check with the native acknowledgement owner")
            provision_native_acknowledgement(connection, native_ack_role, check=check)
        for url, bypass, prefixes in urls:
            row = connection.execute(
                "SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=%s",
                (url.username,),
            ).fetchone()
            if row is None and check:
                raise RuntimeError("Configured runtime role does not exist")
            if row is None:
                connection.execute(
                    sql.SQL(
                        "CREATE ROLE {} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOREPLICATION {} PASSWORD {}"
                    ).format(
                        sql.Identifier(url.username),
                        sql.SQL("BYPASSRLS" if bypass else "NOBYPASSRLS"),
                        sql.Literal(url.password),
                    )
                )
            elif row != (False, bypass):
                raise RuntimeError(
                    "Existing role privileges differ; review explicitly rather than altering them"
                )
            if grants and not check:
                grant_metadata_result_access(connection, url.username, not bypass and prefixes == ("flyquery_",))
            if check:
                check_metadata_delete_grants(connection, url.username, not bypass and prefixes == ("flyquery_",))
                check_metadata_result_grants(connection, url.username, not bypass and prefixes == ("flyquery_",))
            if chroma_projection and not bypass and prefixes == ("canon_",):
                provision_chroma_projection(connection, url.username, check=check)
            if (grants or check) and not bypass and prefixes in {("canon_",), ("flyquery_",)}:
                signature = (
                    "public.canon_claim_source_writes(text,text,text[])" if prefixes == ("canon_",)
                    else "public.flyquery_claim_dataset_writes(text,uuid,uuid[])"
                )
                if check:
                    if not connection.execute("SELECT has_function_privilege(%s,%s,'EXECUTE')",
                                              (url.username, signature)).fetchone()[0]:
                        raise RuntimeError("Native writer cannot claim its root set")
                else:
                    connection.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                        sql.SQL(signature), sql.Identifier(url.username)
                    ))
            if not check:
                connection.execute(
                    sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                        sql.Identifier(admin.database), sql.Identifier(url.username)
                    )
                )
                connection.execute(
                    sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(url.username))
                )
            if grants and not check:
                for (name,) in connection.execute(
                    "SELECT tablename FROM pg_tables WHERE schemaname='public'"
                ):
                    if name.startswith(prefixes) and name not in _FEED_UPDATES and name not in {
                        "koinon_native_version",
                        "koinon_canon_version",
                        "koinon_structured_version",
                    }:
                        grant_table(
                            connection,
                            name,
                            url.username,
                            document_control=bypass and prefixes == ("canon_",),
                            structured_writer=not bypass and prefixes == ("flyquery_",),
                        )
                for (name,) in connection.execute(
                    "SELECT sequence_name FROM information_schema.sequences WHERE sequence_schema='public'"
                ):
                    if name.startswith(prefixes) and name not in {
                        "koinon_native_version",
                        "koinon_canon_version",
                        "koinon_structured_version",
                    }:
                        grant_sequence(connection, name, url.username)
            print(f"{url.username}: configured privilege boundary verified")
        if (folder_verifier_role or provider_observation_role or disable_folder_corporate_identity) and (grants or check):
            provision_folder_identity_policy(connection, disabled=disable_folder_corporate_identity, check=check)
        if provider_observation_role and (grants or check):
            grant_provider_observation(connection, provider_observation_role, check=check)
        elif provider_observation_role and not observer_url:
            raise ValueError("Use --grant or --check for an externally provisioned provider observer")
        elif folder_verifier_role and (grants or check) and connection.execute(
            "SELECT EXISTS (SELECT FROM pg_proc p CROSS JOIN LATERAL aclexplode("
            "coalesce(p.proacl,acldefault('f',p.proowner))) g "
            "WHERE p.oid IN (SELECT to_regprocedure(name) FROM unnest(%s::text[]) AS f(name)) "
            "AND g.grantee<>p.proowner)",
            (list(_OBSERVER_FUNCTIONS),),
        ).fetchone()[0]:
            raise RuntimeError("An active provider observation grant requires its configured login")
        if folder_verifier_role and (grants or check):
            grant_folder_verifier(connection, folder_verifier_role, check=check)
            grant_folder_verifier_consumer(connection, answer_publisher_role, check=check)
        elif folder_verifier_role and not verifier_url:
            raise ValueError("Use --grant or --check for an externally provisioned verifier")
        if folder_verifier_canon_role and (grants or check):
            grant_folder_verifier_canon(connection, folder_verifier_canon_role, check=check)
        elif folder_verifier_canon_role and not verifier_canon_url:
            raise ValueError("Use --grant or --check for an externally provisioned native verifier")
        if claimed_executor_role and (grants or check):
            grant_claimed_executor_role(connection, claimed_executor_role, check=check)
        elif claimed_executor_role and not executor_uri:
            raise ValueError("Use --grant or --check for an externally provisioned executor")
        if contacts_operator_role:
            if check:
                check_contact_operator(connection, contacts_operator_role)
            elif grants:
                grant_contact_operator(connection, contacts_operator_role)
            else:
                raise ValueError("Use --grant or --check with --contacts-operator-role")
        for role, kind in (
            (answer_publisher_role, "publisher"),
            (answer_maintenance_role, "maintenance"),
        ):
            if role:
                if not grants and not check:
                    if process_urls:
                        continue  # Role creation precedes the additive schema migration.
                    raise ValueError("Use --grant or --check with answer proof roles")
                grant_release_proof_role(connection, role, kind=kind, check=check)
        if grants or check:
            provision_provider_feed(
                connection, urls[0][0].username, answer_publisher_role, claimed_executor_role,
                configured_roles=(other_roles | {native_ack_role}) - {admin.username, None}, check=check,
            )
            provision_intake_capacity(
                connection, urls[0][0].username, answer_publisher_role, claimed_executor_role,
                configured_roles=(other_roles | {native_ack_role}) - {admin.username, None}, check=check
            )
            if connection.execute("SELECT to_regprocedure(%s)", (_SOURCE_CREDENTIAL_PRESENT,)).fetchone()[0]:
                for source_role in (urls[0][0].username, answer_publisher_role):
                    if source_role:
                        grant_source_credential_presence(connection, source_role, check=check)
            for url, bypass, prefixes in urls:
                if url.username in {claimed_executor_role, folder_verifier_role, folder_verifier_canon_role, provider_observation_role}:
                    continue  # Dedicated processes already verified their complete permission profiles.
                if url.username == answer_publisher_role:
                    kind = "publisher"
                elif url.username == answer_maintenance_role:
                    kind = "maintenance"
                elif prefixes == ("canon_",) and not bypass:
                    kind = "reader"
                else:
                    kind = "none"
                grant_canon_predicate_role(connection,url.username,kind=kind,check=check)
            # Hosted installations can name pre-provisioned proof logins without giving their URLs here.
            for role in proof_roles:
                if role not in {url.username for url,_,_ in urls}:
                    grant_canon_predicate_role(connection,role,kind="publisher",check=check)
        if proof_roles and (grants or check):
            grant_release_proof_role(connection, urls[0][0].username, kind="api", check=check)
            if connection.execute(
                "SELECT to_regclass('public.koinon_content_structure_publications')"
            ).fetchone()[0]:
                grant_source_structure_role(connection, urls[0][0].username, check=check)
                grant_folder_adoption_api(connection, urls[0][0].username, check=check)
                grant_folder_execution_role(connection, urls[0][0].username, check=check)
                for role, worker in (
                    (answer_publisher_role, True),
                    (answer_maintenance_role, False),
                ):
                    if role:
                        grant_source_structure_role(connection, role, worker=worker, check=check)
                        if worker:
                            grant_folder_execution_role(connection, role, worker=True, check=check)
                            signatures = _installed_operation_functions(connection, _OPERATION_WORKER)
                            if signatures:
                                _grant_adoption_process_interface(connection, role, signatures, check=check)

    if grants or check:
        canon = next(url for url,bypass,prefixes in urls if not bypass and prefixes == ("canon_",))
        register_colocated_canon(admin, canon, check=check)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grant", action="store_true", help="Grant scoped DML after migrations")
    parser.add_argument("--check", action="store_true", help="Read privileges without changes")
    parser.add_argument("--chroma-projection", action="store_true", help="Grant or verify the Canon search projection interface")
    parser.add_argument("--answer-publisher-role", help="Existing isolated trusted worker role")
    parser.add_argument("--answer-maintenance-role", help="Existing isolated trusted maintenance role")
    parser.add_argument("--disable-folder-corporate-identity", action="store_true",
                        help="Clear the pinned corporate issuer for folder verification, or check it is unset")
    parser.add_argument("--provider-observation-role", help="Existing isolated provider observation login")
    parser.add_argument("--folder-verifier-canon-role", help="Existing isolated native folder reader")
    parser.add_argument("--folder-verifier-role", help="Existing isolated folder-verification login")
    parser.add_argument("--claimed-executor-role", help="Existing isolated file and query executor login")
    parser.add_argument(
        "--contacts-operator-role",
        help="Existing distinct operator role for reviewed delivery contact changes",
    )
    parser.add_argument("--native-ack-role", help="Isolated non-login owner of the publication acknowledgement trigger")
    capacity = parser.add_mutually_exclusive_group()
    capacity.add_argument(
        "--intake-capacity-status", metavar="TENANT", help="Print retained intake usage as JSON"
    )
    capacity.add_argument(
        "--intake-retained-item-limit", type=int, metavar="ITEMS",
        help="Set the installation-wide per-tenant item budget",
    )
    parser.add_argument("--reason", help="Audited reason for changing the retained item limit")
    args = parser.parse_args()
    if args.intake_capacity_status is not None or args.intake_retained_item_limit is not None:
        if any(value for key, value in vars(args).items()
               if key not in {"intake_capacity_status", "intake_retained_item_limit", "reason"}):
            parser.error("Capacity administration must be run separately from role provisioning")
        if args.intake_capacity_status is not None and not args.intake_capacity_status.strip():
            parser.error("--intake-capacity-status requires a tenant")
        if args.intake_retained_item_limit is not None:
            if not 1 <= args.intake_retained_item_limit <= 2**63 - 1 or not (args.reason or "").strip():
                parser.error("Set a positive bigint item limit and provide a nonempty --reason")
        elif args.reason is not None:
            parser.error("--reason requires --intake-retained-item-limit")
        print(json.dumps(intake_capacity_admin(
            tenant=args.intake_capacity_status, limit=args.intake_retained_item_limit, reason=args.reason
        )))
        parser.exit()
    if args.reason is not None:
        parser.error("--reason requires --intake-retained-item-limit")
    provision(
        grants=args.grant,
        check=args.check,
        contacts_operator_role=args.contacts_operator_role,
        native_ack_role=args.native_ack_role,
        answer_publisher_role=args.answer_publisher_role,
        answer_maintenance_role=args.answer_maintenance_role,
        claimed_executor_role=args.claimed_executor_role,
        folder_verifier_role=args.folder_verifier_role,
        folder_verifier_canon_role=args.folder_verifier_canon_role,
        provider_observation_role=args.provider_observation_role,
        disable_folder_corporate_identity=args.disable_folder_corporate_identity,
        chroma_projection=args.chroma_projection,
    )
