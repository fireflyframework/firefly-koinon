# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Immutable API evidence survives validation cleanup and mapping evolution."""

from sqlalchemy import inspect, text

TABLES = (
    "koinon_content_mapping_validations",
    "koinon_content_policies",
    "koinon_content_policy_operations",
    "koinon_content_control_operations",
)

FAMILY_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_guard_source_api_family() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
  IF TG_OP='UPDATE' AND NEW.api_version IS DISTINCT FROM OLD.api_version THEN
    RAISE EXCEPTION 'source API family is immutable' USING ERRCODE='23514';
  END IF;
  IF TG_TABLE_NAME='koinon_content_policies' THEN
    IF (NEW.api_version=2 AND
        NEW.policy_json::jsonb->'api_version' IS DISTINCT FROM '2'::jsonb)
      OR (NEW.api_version=1 AND NEW.policy_json::jsonb ? 'api_version' AND
        NEW.policy_json::jsonb->'api_version' IS DISTINCT FROM '1'::jsonb) THEN
      RAISE EXCEPTION 'policy envelope must match API family' USING ERRCODE='23514';
    END IF;
  END IF;
  RETURN NEW;
END $$
"""

POLICY_RECEIPT_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_policy_receipt_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE p public.koinon_content_policies; r jsonb;
BEGIN
  IF TG_OP<>'INSERT' THEN
    RAISE EXCEPTION 'policy receipts are immutable' USING ERRCODE='23514';
  END IF;
  SELECT * INTO p FROM public.koinon_content_policies
    WHERE id=NEW.policy_id AND tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id
      AND owner=NEW.owner;
  r=NEW.result_json::jsonb;
  IF p.id IS NULL OR p.api_version IS DISTINCT FROM NEW.api_version
    OR p.revision<>NEW.result_policy_revision
    OR (NEW.action='apply' AND NEW.expected_policy_revision IS DISTINCT FROM p.revision)
    OR (NEW.action='review' AND NEW.expected_policy_revision IS DISTINCT FROM
        CASE WHEN p.revision=1 THEN NULL ELSE p.revision-1 END)
    OR jsonb_typeof(r) IS DISTINCT FROM 'object' OR octet_length(r::text)>16384
    OR (SELECT count(*) FROM jsonb_object_keys(r))<>11
    OR r IS DISTINCT FROM jsonb_build_object(
      'schema','koinon.source-policy-operation.v'||NEW.api_version::text,'receipt_id',NEW.id,
      'operation_id',NEW.operation_id,'action',NEW.action,'mapping_id',NEW.mapping_id,
      'policy_id',NEW.policy_id,'expected_policy_revision',NEW.expected_policy_revision,
      'result_policy_revision',NEW.result_policy_revision,'review_digest',p.review_digest,
      'review_expires_at',r->>'review_expires_at',
      'disposition',CASE WHEN NEW.action='apply' THEN 'accepted' ELSE 'reviewed' END)
    OR jsonb_typeof(r->'review_expires_at') IS DISTINCT FROM 'string'
    OR (r->>'review_expires_at')::timestamptz IS DISTINCT FROM p.review_expires_at
  THEN RAISE EXCEPTION 'invalid policy operation receipt' USING ERRCODE='23514'; END IF;
  RETURN NEW;
EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow THEN
  RAISE EXCEPTION 'invalid policy operation receipt expiry' USING ERRCODE='23514';
END $$
"""


def statements():
    yield FAMILY_GUARD
    yield POLICY_RECEIPT_GUARD
    yield (
        "REVOKE ALL ON FUNCTION public.koinon_guard_source_api_family(),"
        "public.koinon_policy_receipt_guard() FROM PUBLIC"
    )
    for table in TABLES:
        yield f"DROP TRIGGER IF EXISTS aa_guard_source_api_family ON public.{table}"
        yield (
            f"CREATE TRIGGER aa_guard_source_api_family BEFORE INSERT OR UPDATE ON public.{table} "
            "FOR EACH ROW EXECUTE FUNCTION public.koinon_guard_source_api_family()"
        )
    yield "DROP TRIGGER IF EXISTS guard_policy_receipt ON public.koinon_content_policy_operations"
    yield (
        "CREATE TRIGGER guard_policy_receipt BEFORE INSERT OR UPDATE OR DELETE "
        "ON public.koinon_content_policy_operations FOR EACH ROW "
        "EXECUTE FUNCTION public.koinon_policy_receipt_guard()"
    )
    yield "DROP TRIGGER IF EXISTS retain_policy_receipts ON public.koinon_content_policy_operations"
    yield (
        "CREATE TRIGGER retain_policy_receipts BEFORE TRUNCATE "
        "ON public.koinon_content_policy_operations FOR EACH STATEMENT "
        "EXECUTE FUNCTION public.koinon_policy_receipt_guard()"
    )


def install_on_create(_metadata, connection, **_kwargs):
    if connection.dialect.name != "postgresql":
        return
    inspector = inspect(connection)
    if not set(TABLES) <= set(inspector.get_table_names()):
        return
    if any("api_version" not in {c["name"] for c in inspector.get_columns(t)} for t in TABLES):
        return
    for statement in statements():
        connection.execute(text(statement))
