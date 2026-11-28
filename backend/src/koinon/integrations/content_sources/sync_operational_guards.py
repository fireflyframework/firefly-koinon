# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Frozen PostgreSQL operational facts contract installed by primary migration0063."""

from sqlalchemy import inspect, text

RUN_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_content_guard_run() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE cancellation public.koinon_content_control_operations;
  mutable text[] := ARRAY['status','page_sequence','cursor_ciphertext','enumeration_complete',
    'counters_json','updated_at','finished_at','cancel_requested_at','cancel_operation_id',
    'source_checked_at','source_check_kind','completion_outcome','completion_evidence_version',
    'telemetry_revision'];
BEGIN
  IF TG_OP='INSERT' THEN
    IF NOT EXISTS(SELECT 1 FROM public.koinon_content_policies
      WHERE id=NEW.policy_id AND tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id
        AND mapping_revision=NEW.mapping_revision AND accepted_at IS NOT NULL) THEN
      RAISE EXCEPTION 'execution requires an accepted policy' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM public.lattice_jobs WHERE id=NEW.job_id AND tenant_id=NEW.tenant_id
      AND resource_id=NEW.mapping_id AND kind='content.source.reconcile') THEN
      RAISE EXCEPTION 'canonical source Job required' USING ERRCODE='23514';
    END IF;
    IF NEW.cancel_requested_at IS NOT NULL OR NEW.cancel_operation_id IS NOT NULL THEN
      RAISE EXCEPTION 'new execution cannot already be cancelled' USING ERRCODE='23514';
    END IF;
    IF NEW.trigger_kind='retry' THEN
      IF NEW.retry_of_run_id IS NULL OR NEW.retry_of_run_id=NEW.id OR NOT EXISTS(
        SELECT 1 FROM public.koinon_content_sync_runs WHERE id=NEW.retry_of_run_id
          AND tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id
          AND status IN ('failed','partial','reconnect_required','cancelled')) THEN
        RAISE EXCEPTION 'retry requires an eligible retained predecessor' USING ERRCODE='23514';
      END IF;
    ELSIF NEW.retry_of_run_id IS NOT NULL THEN
      RAISE EXCEPTION 'only retries reference a predecessor' USING ERRCODE='23514';
    END IF;
  ELSE
    IF (to_jsonb(NEW)-mutable) IS DISTINCT FROM (to_jsonb(OLD)-mutable)
      OR NEW.page_sequence<OLD.page_sequence OR NEW.page_sequence>OLD.page_sequence+1
      OR (OLD.enumeration_complete AND NOT NEW.enumeration_complete)
      OR (OLD.status NOT IN ('queued','running','reconciling') AND NEW.status<>OLD.status) THEN
      RAISE EXCEPTION 'run identity or checkpoint cannot be rewritten' USING ERRCODE='23514';
    END IF;
    IF (NEW.cancel_requested_at,NEW.cancel_operation_id) IS DISTINCT FROM
        (OLD.cancel_requested_at,OLD.cancel_operation_id) THEN
      IF OLD.cancel_operation_id IS NOT NULL OR NEW.cancel_operation_id IS NULL
        OR NEW.cancel_requested_at IS NULL OR OLD.status NOT IN ('queued','running','reconciling') THEN
        RAISE EXCEPTION 'cancellation request is immutable' USING ERRCODE='23514';
      END IF;
      SELECT * INTO cancellation FROM public.koinon_content_control_operations
        WHERE id=NEW.cancel_operation_id AND tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id;
      IF cancellation.id IS NULL OR NOT (
        (cancellation.action='cancel' AND cancellation.target_run_id=NEW.id)
        OR (cancellation.action='retire' AND cancellation.target_run_id IS NULL)) THEN
        RAISE EXCEPTION 'cancellation requires its exact control receipt' USING ERRCODE='23514';
      END IF;
    END IF;
  END IF;
  RETURN NEW;
END $$
"""

OPERATIONAL_RUN_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_content_guard_operational_run() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE accepted text;
BEGIN
  IF NEW.processing_revision IS NOT NULL AND NEW.processing_revision !~ '^[a-f0-9]{64}$' THEN
    RAISE EXCEPTION 'invalid processing revision' USING ERRCODE='23514';
  END IF;
  IF TG_OP='INSERT' THEN
    IF NEW.telemetry_revision<>0 OR NEW.source_checked_at IS NOT NULL
      OR NEW.source_check_kind IS NOT NULL OR NEW.completion_outcome IS NOT NULL
      OR NEW.completion_evidence_version IS NOT NULL THEN
      RAISE EXCEPTION 'new run has no qualified operational facts' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.telemetry_revision<>OLD.telemetry_revision THEN
    RAISE EXCEPTION 'telemetry revision is database managed' USING ERRCODE='23514';
  END IF;
  IF OLD.status NOT IN ('queued','running','reconciling') AND
    ROW(NEW.source_checked_at,NEW.source_check_kind,NEW.completion_outcome,
      NEW.completion_evidence_version,NEW.finished_at) IS DISTINCT FROM
    ROW(OLD.source_checked_at,OLD.source_check_kind,OLD.completion_outcome,
      OLD.completion_evidence_version,OLD.finished_at) THEN
    RAISE EXCEPTION 'terminal operational facts are immutable' USING ERRCODE='23514';
  END IF;
  IF OLD.source_checked_at IS NOT NULL AND
    ROW(NEW.source_checked_at,NEW.source_check_kind,NEW.completion_outcome,
      NEW.completion_evidence_version,NEW.finished_at) IS DISTINCT FROM
    ROW(OLD.source_checked_at,OLD.source_check_kind,OLD.completion_outcome,
      OLD.completion_evidence_version,OLD.finished_at) THEN
    RAISE EXCEPTION 'qualified operational facts are immutable' USING ERRCODE='23514';
  END IF;
  IF NEW.source_checked_at IS NOT NULL AND OLD.source_checked_at IS NULL THEN
    SELECT accepted_policy_id INTO accepted FROM public.koinon_content_sync_states
      WHERE tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id FOR SHARE;
    IF accepted IS DISTINCT FROM NEW.policy_id OR NOT NEW.enumeration_complete
      OR NEW.status NOT IN ('succeeded','partial') OR NEW.finished_at IS NULL
      OR NEW.source_checked_at>NEW.finished_at OR NEW.source_checked_at<NEW.created_at
      OR NEW.processing_revision IS NULL OR NEW.cancel_requested_at IS NOT NULL THEN
      RAISE EXCEPTION 'complete check requires current qualified terminal run' USING ERRCODE='23514';
    END IF;
  END IF;
  IF to_jsonb(NEW)-'telemetry_revision' IS DISTINCT FROM to_jsonb(OLD)-'telemetry_revision' THEN
    NEW.telemetry_revision:=OLD.telemetry_revision+1;
  END IF;
  RETURN NEW;
END $$
"""

STATE_FACT_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_content_guard_state_facts() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE fact public.koinon_content_sync_runs; candidate text; previous text; field text;
BEGIN
  FOREACH field IN ARRAY ARRAY['last_complete_check_run_id','last_successful_sync_run_id'] LOOP
    candidate:=to_jsonb(NEW)->>field;
    previous:=CASE WHEN TG_OP='UPDATE' THEN to_jsonb(OLD)->>field ELSE NULL END;
    IF candidate IS DISTINCT FROM previous AND candidate IS NOT NULL THEN
      SELECT * INTO fact FROM public.koinon_content_sync_runs
        WHERE tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id AND id=candidate;
      IF fact.id IS NULL OR fact.policy_id<>NEW.accepted_policy_id OR fact.source_checked_at IS NULL
        OR (field='last_successful_sync_run_id' AND fact.completion_outcome IS NULL) THEN
        RAISE EXCEPTION 'state fact must reference qualified current policy run' USING ERRCODE='23514';
      END IF;
      IF previous IS NOT NULL AND EXISTS(SELECT 1 FROM public.koinon_content_sync_runs prior
        WHERE prior.id=previous AND prior.tenant_id=NEW.tenant_id AND prior.mapping_id=NEW.mapping_id
          AND prior.policy_id=NEW.accepted_policy_id
          AND (prior.finished_at,prior.created_at,prior.id)>(fact.finished_at,fact.created_at,fact.id)) THEN
        RAISE EXCEPTION 'state fact cannot regress' USING ERRCODE='23514';
      END IF;
    ELSIF candidate IS NULL AND previous IS NOT NULL AND NEW.accepted_policy_id=OLD.accepted_policy_id THEN
      RAISE EXCEPTION 'qualified state fact cannot be cleared' USING ERRCODE='23514';
    END IF;
  END LOOP;
  RETURN NEW;
END $$
"""

EVIDENCE_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_content_guard_completion_evidence() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE run public.koinon_content_sync_runs; prior public.koinon_content_sync_completion_evidence;
BEGIN
  IF TG_OP<>'INSERT' THEN
    RAISE EXCEPTION 'completion evidence is append-only' USING ERRCODE='23514';
  END IF;
  SELECT * INTO run FROM public.koinon_content_sync_runs
    WHERE tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id AND id=NEW.run_id FOR UPDATE;
  SELECT * INTO prior FROM public.koinon_content_sync_completion_evidence
    WHERE tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id AND run_id=NEW.run_id
      AND work_id=NEW.work_id;
  IF prior.run_id IS NOT NULL THEN
    IF to_jsonb(prior) IS NOT DISTINCT FROM to_jsonb(NEW) THEN RETURN NULL; END IF;
    RAISE EXCEPTION 'completion evidence idempotency conflict' USING ERRCODE='23514';
  END IF;
  IF run.id IS NULL OR run.status NOT IN ('queued','running','reconciling')
    OR run.source_checked_at IS NOT NULL OR run.processing_revision IS NULL
    OR NOT EXISTS(SELECT 1 FROM public.koinon_content_sync_observations o
      WHERE o.tenant_id=NEW.tenant_id AND o.mapping_id=NEW.mapping_id AND o.run_id=NEW.run_id
        AND o.work_id=NEW.work_id AND o.object_id=NEW.object_id AND o.generation=NEW.generation) THEN
    RAISE EXCEPTION 'completion evidence requires an observed open run identity' USING ERRCODE='23514';
  END IF;
  IF NEW.published_sha256 IS NOT NULL AND NEW.published_sha256 !~ '^[a-f0-9]{64}$' THEN
    RAISE EXCEPTION 'invalid completion digest' USING ERRCODE='23514';
  END IF;
  IF NEW.outcome='searchable_file' AND (NEW.attempt_id IS NULL
    OR NEW.published_native_version_id IS NULL OR NEW.published_local_revision IS NULL
    OR NEW.published_sha256 IS NULL) THEN
    RAISE EXCEPTION 'file completion requires exact publication identity' USING ERRCODE='23514';
  END IF;
  IF NEW.attempt_id IS NOT NULL AND NOT EXISTS(
    SELECT 1 FROM public.koinon_content_imports a WHERE a.id=NEW.attempt_id
      AND a.tenant_id=NEW.tenant_id AND a.mapping_id=NEW.mapping_id AND a.object_id=NEW.object_id) THEN
    RAISE EXCEPTION 'completion attempt identity mismatch' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$
"""

SETTLEMENT_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_content_guard_operational_settlement() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE run public.koinon_content_sync_runs; state public.koinon_content_sync_states;
BEGIN
  IF TG_OP='UPDATE' AND OLD.source_checked_at IS NOT NULL THEN RETURN NULL; END IF;
  SELECT * INTO run FROM public.koinon_content_sync_runs WHERE id=NEW.id;
  IF run.source_checked_at IS NULL THEN RETURN NULL; END IF;
  SELECT * INTO state FROM public.koinon_content_sync_states
    WHERE tenant_id=run.tenant_id AND mapping_id=run.mapping_id;
  IF state.accepted_policy_id IS DISTINCT FROM run.policy_id
    OR state.last_complete_check_run_id IS DISTINCT FROM run.id
    OR NOT EXISTS(SELECT 1 FROM public.lattice_jobs j WHERE j.id=run.job_id
      AND j.tenant_id=run.tenant_id AND j.resource_id=run.mapping_id AND j.status='succeeded') THEN
    RAISE EXCEPTION 'qualified facts and canonical Job must settle atomically' USING ERRCODE='23514';
  END IF;
  IF run.completion_outcome IS NOT NULL THEN
    IF state.last_successful_sync_run_id IS DISTINCT FROM run.id OR EXISTS(
      SELECT 1 FROM public.koinon_content_sync_observations o
      WHERE o.tenant_id=run.tenant_id AND o.mapping_id=run.mapping_id AND o.run_id=run.id
        AND NOT EXISTS(SELECT 1 FROM public.koinon_content_sync_completion_evidence e
          WHERE e.tenant_id=o.tenant_id AND e.mapping_id=o.mapping_id AND e.run_id=o.run_id
            AND e.work_id=o.work_id AND e.object_id=o.object_id AND e.generation=o.generation)) THEN
      RAISE EXCEPTION 'successful sync requires every observed checked identity' USING ERRCODE='23514';
    END IF;
    IF (run.completion_outcome='changes_applied') IS DISTINCT FROM EXISTS(
      SELECT 1 FROM public.koinon_content_sync_completion_evidence e
      WHERE e.tenant_id=run.tenant_id AND e.mapping_id=run.mapping_id AND e.run_id=run.id AND e.changed) THEN
      RAISE EXCEPTION 'completion outcome differs from acknowledged changes' USING ERRCODE='23514';
    END IF;
  END IF;
  RETURN NULL;
END $$
"""

PROCESSING_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_content_guard_preparation_processing() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
  IF (TG_OP='UPDATE' AND NEW.processing_revision IS DISTINCT FROM OLD.processing_revision)
    OR (NEW.processing_revision IS NOT NULL AND NEW.processing_revision !~ '^[a-f0-9]{64}$') THEN
    RAISE EXCEPTION 'preparation processing revision is immutable' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$
"""

BATCH_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_content_guard_completion_batch() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
  IF (SELECT count(*) FROM inserted_completion)>500 THEN
    RAISE EXCEPTION 'completion evidence batch exceeds500 identities' USING ERRCODE='23514';
  END IF;
  RETURN NULL;
END $$
"""

OBSERVATION_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_content_guard_operational_observation() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE run public.koinon_content_sync_runs;
BEGIN
  SELECT * INTO run FROM public.koinon_content_sync_runs
    WHERE tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id AND id=NEW.run_id FOR UPDATE;
  IF run.id IS NULL OR run.status NOT IN ('queued','running','reconciling')
    OR run.source_checked_at IS NOT NULL THEN
    RAISE EXCEPTION 'terminal run observation set is closed' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$
"""


def statements() -> tuple[str, ...]:
    functions = (
        RUN_GUARD,
        STATE_GUARD,
        OPERATIONAL_RUN_GUARD,
        STATE_FACT_GUARD,
        EVIDENCE_GUARD,
        SETTLEMENT_GUARD,
        PROCESSING_GUARD,
        BATCH_GUARD,
        OBSERVATION_GUARD,
    )
    triggers = (
        ("guard_sync_run", "koinon_content_sync_runs", "INSERT OR UPDATE", "koinon_content_guard_run"),
        ("guard_sync_state", "koinon_content_sync_states", "INSERT OR UPDATE", "koinon_content_guard_state"),
        (
            "guard_sync_telemetry",
            "koinon_content_sync_runs",
            "INSERT OR UPDATE",
            "koinon_content_guard_operational_run",
        ),
        (
            "guard_sync_state_facts",
            "koinon_content_sync_states",
            "INSERT OR UPDATE",
            "koinon_content_guard_state_facts",
        ),
        (
            "guard_completion_evidence",
            "koinon_content_sync_completion_evidence",
            "INSERT OR UPDATE OR DELETE OR TRUNCATE",
            "koinon_content_guard_completion_evidence",
        ),
        (
            "guard_preparation_processing",
            "koinon_content_mapping_validations",
            "INSERT OR UPDATE",
            "koinon_content_guard_preparation_processing",
        ),
        (
            "guard_operational_observation",
            "koinon_content_sync_observations",
            "INSERT",
            "koinon_content_guard_operational_observation",
        ),
    )
    result: list[str] = list(functions)
    for name, table, events, function in triggers:
        result.append(f"DROP TRIGGER IF EXISTS {name} ON public.{table}")
        # TRUNCATE has no row trigger; the statement fence is installed separately.
        result.append(
            f"CREATE TRIGGER {name} BEFORE {events.replace(' OR TRUNCATE', '')} "
            f"ON public.{table} FOR EACH ROW EXECUTE FUNCTION public.{function}()"
        )
    result.extend(
        (
            "DROP TRIGGER IF EXISTS retain_completion_evidence ON "
            "public.koinon_content_sync_completion_evidence",
            "CREATE TRIGGER retain_completion_evidence BEFORE TRUNCATE ON "
            "public.koinon_content_sync_completion_evidence FOR EACH STATEMENT "
            "EXECUTE FUNCTION public.koinon_content_guard_completion_evidence()",
            "DROP TRIGGER IF EXISTS bound_completion_batch ON public.koinon_content_sync_completion_evidence",
            "CREATE TRIGGER bound_completion_batch AFTER INSERT ON "
            "public.koinon_content_sync_completion_evidence REFERENCING NEW TABLE AS inserted_completion "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.koinon_content_guard_completion_batch()",
            "DROP TRIGGER IF EXISTS settle_operational_facts ON public.koinon_content_sync_runs",
            "CREATE CONSTRAINT TRIGGER settle_operational_facts AFTER INSERT OR UPDATE ON "
            "public.koinon_content_sync_runs DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            "WHEN (NEW.source_checked_at IS NOT NULL) "
            "EXECUTE FUNCTION public.koinon_content_guard_operational_settlement()",
        )
    )
    return tuple(result)


def install_on_create(_metadata, connection, **_kwargs):
    """Use identical enforcement for fresh full metadata PostgreSQL databases."""
    if connection.dialect.name != "postgresql":
        return
    required = {
        "koinon_content_sync_completion_evidence",
        "koinon_content_sync_runs",
        "koinon_content_sync_states",
        "koinon_content_mapping_validations",
        "koinon_content_sync_observations",
        "koinon_content_control_operations",
    }
    if not required <= set(inspect(connection).get_table_names()):
        return
    if connection.scalar(text("SELECT to_regprocedure('public.koinon_content_guard_operational_run()')")):
        return
    for statement in statements():
        connection.execute(text(statement))


STATE_GUARD = """
CREATE OR REPLACE FUNCTION public.koinon_content_guard_state()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE mapping public.koinon_content_mappings; policy public.koinon_content_policies;
  maintenance text[] := ARRAY['scheduler_last_attempt_at','scheduler_retry_not_before',
    'scheduler_claim_token','scheduler_claim_until','scheduler_claim_policy_id',
    'scheduler_claim_control_revision','scheduler_claim_occurrence_at','scheduler_failure_count',
    'last_complete_check_run_id','last_successful_sync_run_id'];
BEGIN
  IF NEW.scheduler_claim_token IS NOT NULL AND
    (NOT NEW.enabled OR NEW.scheduler_claim_policy_id<>NEW.accepted_policy_id
     OR NEW.scheduler_claim_control_revision<>NEW.revision
     OR NEW.scheduler_claim_occurrence_at IS DISTINCT FROM NEW.next_run_at
     OR NEW.scheduler_claim_until<=NEW.scheduler_last_attempt_at) THEN
    RAISE EXCEPTION 'scheduler claim must bind current occurrence' USING ERRCODE='23514';
  END IF;
  IF TG_OP='UPDATE' THEN
    IF NEW.scan_generation=OLD.scan_generation AND
      (NEW.scan_observed_count<OLD.scan_observed_count OR
       (OLD.scan_max_items IS NOT NULL AND NEW.scan_max_items IS DISTINCT FROM OLD.scan_max_items)) THEN
      RAISE EXCEPTION 'scan accounting is monotonic within generation' USING ERRCODE='23514';
    END IF;
    IF NEW.last_complete_scan_generation>OLD.last_complete_scan_generation AND
      (NEW.scan_max_items IS NULL OR NEW.scan_observed_count>NEW.scan_max_items) THEN
      RAISE EXCEPTION 'complete scan requires captured work bound' USING ERRCODE='23514';
    END IF;
    IF to_jsonb(NEW)-maintenance=to_jsonb(OLD)-maintenance THEN RETURN NEW; END IF;
    IF NEW.tenant_id<>OLD.tenant_id OR NEW.mapping_id<>OLD.mapping_id
      OR NEW.revision<>OLD.revision+1 OR NEW.scan_generation<OLD.scan_generation
      OR NEW.last_complete_scan_generation<OLD.last_complete_scan_generation THEN
      RAISE EXCEPTION 'sync state revision must advance' USING ERRCODE='23514';
    END IF;
  ELSIF NEW.last_complete_scan_generation>0 AND
    (NEW.scan_max_items IS NULL OR NEW.scan_observed_count>NEW.scan_max_items) THEN
    RAISE EXCEPTION 'complete scan requires captured work bound' USING ERRCODE='23514';
  END IF;
  SELECT * INTO mapping FROM public.koinon_content_mappings
    WHERE tenant_id=NEW.tenant_id AND id=NEW.mapping_id;
  SELECT * INTO policy FROM public.koinon_content_policies
    WHERE tenant_id=NEW.tenant_id AND mapping_id=NEW.mapping_id AND id=NEW.accepted_policy_id;
  IF mapping.id IS NULL OR policy.accepted_at IS NULL THEN
    RAISE EXCEPTION 'accepted policy required' USING ERRCODE='23514';
  END IF;
  PERFORM pg_advisory_xact_lock(hashtextextended(
    jsonb_build_array(mapping.tenant_id,mapping.provider,mapping.external_tenant,mapping.drive_id)::text,0));
  IF NEW.enabled AND (policy.mapping_revision<>mapping.revision OR EXISTS (
    SELECT 1 FROM public.koinon_content_sync_states other
    JOIN public.koinon_content_mappings m ON m.id=other.mapping_id AND m.tenant_id=other.tenant_id
    JOIN public.koinon_content_policies p ON p.id=other.accepted_policy_id AND p.tenant_id=other.tenant_id
    WHERE other.enabled AND other.tenant_id=NEW.tenant_id AND other.mapping_id<>NEW.mapping_id
      AND m.provider=mapping.provider AND m.external_tenant IS NOT DISTINCT FROM mapping.external_tenant
      AND m.drive_id=mapping.drive_id
      AND (p.root_ancestry_json::jsonb @> jsonb_build_array(mapping.root_id)
        OR policy.root_ancestry_json::jsonb @> jsonb_build_array(m.root_id))
  )) THEN RAISE EXCEPTION 'source root overlaps or accepted revision is stale' USING ERRCODE='23514'; END IF;
  RETURN NEW;
END $$
"""
