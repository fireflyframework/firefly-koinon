# Schema and role changes

Only a controlled migration process receives `KOINON_MIGRATION_DATABASE_URL`. API processes receive separate primary, Document knowledge runtime/control, and Structured knowledge runtime/control URLs. Each URL selects an explicit named native datasource. Runtime roles are neither superusers nor RLS bypass roles. The two control roles deliberately bypass RLS for narrowly scoped provisioning; arbitrary request-selected access must never use them.

The migration command takes a PostgreSQL advisory lock and upgrades three preserved histories with separate version tables: `koinon_native_version`, `koinon_canon_version`, and `koinon_structured_version`. Internal history labels stay stable for compatibility. Native revisions cover catalog/jobs, resource bindings, native SQL session/concurrency tables, and assistant/chat records. Runtime schema policy is `validate`; API startup does not generate production DDL.

```sh
backend/.venv/bin/python deploy/run.py --env-file /private/migration.env -- backend/.venv/bin/python deploy/provision_roles.py
backend/.venv/bin/python deploy/run.py --env-file /private/migration.env -- backend/.venv/bin/python deploy/migrate.py
backend/.venv/bin/python deploy/run.py --env-file /private/migration.env -- backend/.venv/bin/python deploy/provision_roles.py --grant
backend/.venv/bin/python deploy/run.py --env-file /private/migration.env -- backend/.venv/bin/python deploy/migrate.py --check
backend/.venv/bin/python deploy/run.py --env-file /private/migration.env -- backend/.venv/bin/python deploy/provision_roles.py --check
```

For folder synchronization, point the primary, Canon and Structured connections at the same database in the same PostgreSQL cluster. Keep each runtime and control credential separate. This lets the acknowledgement trigger verify the native file version in the transaction that records completion.

Pass `--native-ack-role koinon_native_ack` to both post-migration `provision_roles.py --grant` and `provision_roles.py --check`. Use a dedicated role name for each deployment. The grant command creates a non-login role and assigns it ownership of the trigger that verifies a document or dataset receipt. The primary API and both native runtimes keep their separate roles. Qualified folder acknowledgements require this owner, the relevant native evidence, and the native root lock through commit.

For folder synchronization, supply the worker's `KOINON_ANSWER_PUBLISHER_DATABASE_URL` and the maintenance process's `KOINON_ANSWER_MAINTENANCE_DATABASE_URL` when provisioning roles. Starting with native revision `0098`, the worker can save encrypted provider checkpoints and append change receipts. The API can read the fields that identify pending changes affecting an item or its descendants. The isolated file executor can read the columns it needs to decide whether publication must wait. Only the sync worker can read encrypted checkpoints. The maintenance and legacy Structured roles have no access to the five provider feed tables. Run the post-migration `--grant` and `--check` commands before restarting these processes. If the check reports unexpected feed grants, inspect the named role and table before resuming synchronization.

The initial operator must install vector/pgcrypto extensions and create roles. Restrict that authority to the migration job. Inherited role bootstrap now creates NOLOGIN roles without executable default passwords; generated runtime credentials are separate. The intentional patch and upstream hash are recorded in the Structured knowledge package provenance directory.

Provisioning refuses an existing role with conflicting superuser/RLS privileges. Review mismatches explicitly. Grants cover scoped table families/sequences, exclude migration-version tables and do not grant schema creation. Reapply grants after adding tables. `--check` verifies role boundaries; also verify application CRUD and RLS using runtime credentials.

An unqualified `alembic_version` table requires reviewed history mapping. Do not stamp, delete version rows or replay migrations to bypass this guard. This deployment does not automatically adopt a separate installation's data. Back up first, test the exact upgrade on a restored copy, then schedule migration and restart separately. Automatic downgrade is disabled; use a reviewed recovery plan.

## Diagnose a folder database startup failure

Folder synchronization checks the database connection and writer roles before accepting work.
Use the startup message to choose the next check.

| Startup message | What to check |
| --- | --- |
| Database readiness check timed out | Check PostgreSQL response times and connection pool saturation. Startup retries a timed-out check once in a fresh transaction. |
| Database readiness check is unavailable | Confirm that the process can connect to each configured database endpoint. Check the PostgreSQL and application logs for that startup attempt. |
| Restricted writer roles required on the same PostgreSQL database | Verify the database name and effective login for each runtime connection. Compare the roles and grants with the provisioning procedure above. |

## Enable mixed-folder processing

Use the same installation ingestion profile for the API and every worker. It determines the file formats, parser limits and processing revisions shown during folder review. Set up the versioned, retained object store before starting workers. A worker checks that it can retain and read an exact version.

Before switching writers, finish in-flight work and stop older API, worker, and maintenance processes that write Canon or Structured data. Verify all three migration heads and the dedicated acknowledgement role with the commands above. With the migration identity, enable both writer guards in one transaction in the shared product database.

```sql
BEGIN;
SELECT canon_revision.enforce_writers(true);
SELECT structured_revision.enforce_writers(true);
COMMIT;
```

Both functions lock the affected tables while switching guards. A lock timeout rolls back the transaction. Drain the remaining writer before retrying. Start the updated API and workers. In **Synchronizations**, choose a folder containing a supported document and spreadsheet. Check both files and their processing types in the preview, approve the review, then start a sync and open its run history. If processing is unavailable, the review stays available for retry. Check that a worker uses the same ingestion settings, that its database role is provisioned, and that its retained object store is accessible.

## Verify retained answers after cutover

Use the maintenance connection provisioned for this deployment in `KOINON_ANSWER_MAINTENANCE_DATABASE_URL`. Obtain `coverage_epoch` from the operator's completed release-proof cutover. Run the following commands from the repository root with the installed backend environment. Keep the same job name, tenant scope and epoch when resuming.

```bash
backend/.venv/bin/python deploy/backfill_answer_release_proofs.py --job retained-answers --coverage-epoch "$coverage_epoch"
backend/.venv/bin/python deploy/backfill_answer_release_proofs.py --job retained-answers --coverage-epoch "$coverage_epoch" --audit
```

Run the first command in batches until it reports `state=complete`, then run the audit. Each invocation prints one JSON report. Exit code 2 means work remains. Check the reported state and retry delay before resuming. An audit requested before discovery completes returns `coverage_pending` and leaves the discovery job available to its worker. Exit code 1 means the command could not complete. Check the maintenance role, migrations and claim lease.

For the selected scope, a successful audit reports `state=complete` and `coverage_ready=true`. A later change to protected records invalidates that evidence. Rerun the audit before using the result for a rollout. The maintenance command leaves endpoint activation under separate deployment control.

## Preserve personal preferences during an upgrade

Native revision `koinon_0042_profile_preferences` follows `koinon_0041_email_recovery` and adds an initialization marker to existing profiles. Apply it before starting application code that uses device-based regional preferences. An image-only application update does not apply this migration.

The migration preserves every existing locale and time zone, including explicit `en-US` and `UTC` choices. It marks existing profiles as initialized, so signing in from another device does not replace those choices. Newly created profiles can initialize their regional settings once from the browser; an explicit profile update always remains available. Corporate directory synchronization does not overwrite these personal settings.

After upgrading, open **Your account**, then **Profile & preferences**, and verify that a previously saved locale and time zone are unchanged. Check a new user's first sign-in separately, including a second sign-in from a device with different settings. The [profile guide](profiles-and-tokens.md) explains the controls and the equivalent SDK operations.

## Document index provisioning

Document index provisioning is a product-only extension in `packages/canon/migrations/koinon_versions`. The deployment wrapper combines it with the preserved document history. Standalone document installations retain `0017_embedding_sets`; the product resolves `0018_index_provisioning` on the same parent. Relocating the unchanged source does not change an applied revision or require a rollback or data reset.

The registration table is excluded from ordinary document DML grants. Its runtime role has no registration or provisioning-function privileges. The control role receives registration SELECT/INSERT and the narrow function EXECUTE; UPDATE/DELETE remain denied. Re-run the reviewed role-provisioning command after migrations to establish this boundary.

Copyright 2026 Firefly Software Foundation. Licensed under Apache-2.0. Made with <3.
