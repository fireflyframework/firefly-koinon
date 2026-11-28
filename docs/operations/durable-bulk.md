<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Durable bulk staging and deployment

Bulk staging is an independent private storage profile. Setting the final document,
attachment or dataset object store does not configure staged originals. Clients
supply bounded manifests and bytes; they cannot select object keys, containers,
filesystem paths, credentials or deployment worker settings.

## Independent container replicas

Use PostgreSQL plus a shared private Azure Blob or GCS namespace for independent API
and file-worker replicas. Every replica must select the same staging profile and
prefix. An immutable storage identity is recorded with each new attempt. A restart
with a different profile fails closed for retained originals; changing an endpoint
or copying a directory is not an implicit migration.

```yaml
koinon:
  knowledge:
    bulk:
      storage_backend: azure
      azure_account_url: https://your-account.blob.core.windows.net
      azure_container: private-bulk
      azure_prefix: staged-originals
      storage_request_timeout_seconds: 10
      upload_lease_seconds: 180
      recovery_lease_seconds: 90
      max_local_storage_operations: 1
```

Provision the private namespace and narrow runtime object permissions separately.
Azure uses the shared storage adapter's approved credential chain, including managed
identity when configured by the deployment. Do not put keys or SAS URLs into this
profile or client requests. GCS uses `storage_backend: gcs` with `gcs_bucket`, optional
`gcs_project` and `gcs_prefix`, and its deployment-managed credential chain. S3 bulk
staging is explicitly unsupported until its adapter has qualified conditional-create
semantics; a final-object S3 profile does not change that boundary.

Azure creates without overwrite; GCS uses generation-zero creation. Reads enforce
length/hash bounds and provider revision conditions. A different retained object at
an admitted key is a collision, never permission to overwrite it. API and worker
processes need only database/object connectivity, not a shared POSIX mount.

## Preserve versions from synchronized folders

Configure the source synchronization worker with a private, versioned S3 bucket
with Object Lock enabled. Each accepted document or spreadsheet gets its own
retained object version. If processing stops after upload, the worker verifies
the recorded version and resumes using those bytes, even if the source has changed.

1. Enable versioning and Object Lock on the bucket. Give the worker a role that
   can create objects with a legal hold, read the held versions, inspect their
   holds, and list versions under its prefix. Restrict writes to requests with
   the legal hold set to `ON`. Reserve deletion and hold release for a separate
   administrative identity.
2. Install the backend's `storage-s3` extra on the worker. Supply credentials
   through the deployment's AWS credential chain.
3. Set the following variables in the worker environment, replacing the bucket,
   prefix, and region with the values provisioned for this installation.

```sh
KOINON_RETAINED_ORIGINALS_BACKEND=s3
KOINON_RETAINED_ORIGINALS_S3_BUCKET=koinon-originals
KOINON_RETAINED_ORIGINALS_S3_PREFIX=source-sync
KOINON_RETAINED_ORIGINALS_S3_REGION=us-east-1
```

Use `KOINON_RETAINED_ORIGINALS_S3_KMS_KEY_ID` when using a customer-managed
encryption key. Keep the endpoint, bucket, prefix, region, and encryption key
stable across worker restarts. A change to the recorded storage route stops
recovery so the operator can restore the original configuration.

### Run the local MinIO checks

Start Docker. Run these commands from the repository root. The fixture starts MinIO on a temporary loopback port,
creates an Object Lock bucket, and stops the container after the tests.

```sh
uv sync --project backend --locked --extra dev --group minio-tests
cd backend
.venv/bin/python -m pytest -q tests/storage/test_version_retention_minio.py
```

The suite checks recovery after an interrupted write, reading an exact version,
and denial of deletion or hold release with restricted worker credentials.
To use a running local MinIO instance for manual testing, set
`KOINON_RETAINED_ORIGINALS_S3_ENDPOINT_URL` to its loopback URL.

## Local compatibility

The default `storage_backend: local` retains `storage_root`. The root must already
exist, be an absolute canonical directory without symlinks, have mode `0700`, and
remain private to the service identity. Local writes publish create-only files with
atomic link and directory durability. Every consumer still needs access to that
same durable filesystem; a local or ephemeral container directory does not become
shared storage merely because database fencing is enabled.

The capability response reports `private_local_posix`, `private_azure_blob`, or
`private_gcs_object`, the corresponding topology, and
`primary_database_generation_lease`. Those describe the implementation contract,
not acceptance evidence for a particular deployment, identity, provider or restore.

## Reading processing progress

Availability reads authorize each selected file against its current catalog ancestry.
The service loads that ancestry in batches within a fresh primary database snapshot,
observes native processing, then checks authority again in a separate fresh snapshot.
The processing history uses the same batching for its visible page. These snapshots
do not share a permission cache across requests, so a revoked membership, archived
ancestor or changed project boundary can prevent a response that was initially allowed.

In a synthetic PostgreSQL regression, selecting either one or 25 documents requires
14 primary SQL statements for the availability observation, down from 62 for the
25-document case. This count excludes native observations and is not a production
latency target. Native checks still inspect current text, chunks and vectors; their
work grows with the selected content even when the number of SQL statements is fixed.
Measure both query counts and rows inspected when sizing refresh traffic for large files.

## Writer ownership, retries and recovery

Each admitted attempt has its own immutable registered key. A short primary
transaction reserves its byte/concurrency budgets and creates an internal writer
owner token, generation and database-clock lease before reading the request body.
No database connection or row lock is held over body streaming or object SDK I/O.
Before writing and before selecting a winner, current authority, manifest identity
and the exact live writer generation are checked again. Tokens remain server-only.

A same-key replay never becomes a writer. It may return a verified receipt, or report
an unresolved original as pending. Explicit recovery first commits a new verification
generation that fences the old writer, then reads and verifies only its registered
object. A final primary transaction checks the verifier lease, current batch revision
and authority before publishing a receipt. A crashed recovery retains its pending
action; the same key may resume read-only verification after its verifier lease
expires. It cannot reset attempt/action limits or replay an upload.

When logical admission is full, bounded metadata maintenance fences expired writer
or verifier generations and releases only their own logical permits. This performs
no object I/O and infers no successful original. Uncertain originals still require
explicit recovery. Existing winners and native receipts remain immutable.

Lease expiry does not prove physical SDK termination. A stale operation can finish
only at its own immutable attempt key, leaving accounted-for orphan bytes; its late
finish or cleanup cannot publish or release a newer operation's permit. The process
also bounds live body/write owners and SDK operations independently. Cancellation
drains admitted SDK work; shutdown rejects new staging I/O and drains owned calls.
Socket timeouts are not hard process deadlines. Budget physical overlap across
replica maxima, overlapping revisions and the platform's shutdown grace period.

The HTTP body has an admitted-size bound and a 120-second deadline. Choose upload and
verification leases to cover normal body/transport/verification budgets with margin.
The raw upload spools into an owned bounded file rather than a whole-file byte array.
Do not assume that a logical lease cancels a blocked thread or size the whole worker
from a single parser limit. Cloud multipart or
resumable sessions also require provider lifecycle policy.

The [typed Library file profile](../reference/library-file-ingestion.md) supplies the
128 MiB raw, 512 MiB batch and 256 MiB expansion bounds.

Configure [ingestion resources](ingestion-resources.md) separately from staging and
query execution. Object storage does not remove parser memory or local scratch.

## Recover a failed processing attempt

After correcting a deployment or processing-context failure, preserve the existing batch and original. Use the [Library recovery review or typed SDK processing-recovery operations](../guides/bulk-intake.md#recover-processing-without-uploading-the-original-again). The server offers an action only after checking current owner/token authority, destination, attempt bounds, worker leases and native state. An unknown outcome does not authorize another attempt. A prepared publication cannot silently become a parsing/model retry if its state changes.

`original_receipt_state` is the retained database receipt observation; it does not perform a new cloud-object read. Verify the original explicitly when a current storage check is needed. A recovery acknowledgment is separate from eventual processing and search availability. Do not repair a failed item by changing its owner, resetting counters or directly updating job rows.

If an older job is marked `failed` with error `dbapi`, inspect its processing recovery record individually. Choose `acknowledge_commit` only when the recovery record offers that action for the verified native result. The upgrade leaves historical failed jobs available for operator review.

## Retention and rollout

### Recover an original affected by the pinned-receipt migration

An upload can finish writing its private object while PostgreSQL rejects the
transaction that records its pinned reference. Installations through native
revision `koinon_0039_answer_release` can encounter this with the error
`Immutable bulk identity or receipt`. The Library upload panel then reports
**Upload outcome not confirmed**. This does not establish that the original is
missing, and it does not mean document extraction has started.

The additive migration `koinon_0040_bulk_pinned` allows the first validated object
reference to be recorded. It checks the registered object key and the admitted
size and digest, then protects that reference from replacement or removal. It
preserves existing upload identities, receipts, counters and writer fences.

To recover an affected upload:

1. Deploy the verified release containing the migration and run the normal scoped
   migration procedure. Confirm the primary database reports
   `koinon_0040_bulk_pinned` or a later reviewed revision before continuing.
2. Inspect the original batch and item under their existing identifiers. Keep the
   original manifest, upload key and storage profile. Do not upload the file again,
   reset its status or create a replacement batch.
3. Use **Reconcile retained original** in the upload panel. Headless clients use
   the original-recovery operation with the current batch revision and a stable
   recovery key, as described in the [bulk intake guide](../guides/bulk-intake.md).
   The service verifies the retained bytes and current access before recording
   the receipt. A missing or mismatched original remains unresolved.
4. Read the resulting receipt and batch state. Only after staging is confirmed,
   review and submit the existing batch for ingestion. A staging receipt alone
   does not prove extraction, embeddings or searchable knowledge are ready.

If recovery has an uncertain outcome, inspect the existing operation before any
further action. Do not disable the database guards or repeat unknown ingestion.

### Preserve retained work during deployment

Apply the additive primary/structured migrations and narrow role grants before
activation. Stop old descriptor-lock bulk executors before enabling the database
fence; they do not understand its tokens. Verified legacy local originals remain
readable locally. Unfinished legacy rows have no recreated writer authority and need
a reviewed cutover. A cloud worker cannot silently reinterpret a legacy local key;
transfer original bytes, their registered locator and integrity evidence explicitly.

Byte reservations include uncertain, missing and late attempt objects. The published
reservation counter remains monotone; the installation Library profile admits at most 16 GiB of lifetime staging
per tenant and four admitted attempts per item. Plan capacity and retention for
the lifetime of the tenant. The service provides neither automatic quota credits nor a deletion workflow. A future append-only
release ledger must prove actual retired staging, a provider barrier against late
writers and independent preservation of authoritative originals before issuing a
credit. Expiry or one negative object read is insufficient.

An uncertain native operation stays inspectable as `reconciling`. Recovery never
automatically replays parsing, embeddings, model work or query execution whose outcome
is unknown. Preserve originals, manifests, native receipts and failures. Do not reset
counters or jobs to make a batch appear successful.

Qualify the installed artifact and actual managed deployment separately from source
and emulator tests: independent processes without shared local directories, process
loss before/after persistence and fencing, delayed SDK completion, current-authority
revocation, scale/rollout overlap, provider throttling, byte budgets and restore.

### Diagnose a folder intake capacity limit

Direct uploads and synchronized folders share tenant capacity. Use the error code
to identify which resource is full before retrying a folder.

| Error code | What consumes capacity | What to do |
| --- | --- | --- |
| `BULK_BATCH_LIMIT` | Active batches for the tenant or the submitting identity. | Let active work finish. Check worker health if batches stop making progress. |
| `BULK_HISTORY_LIMIT` | The default tenant limit is 1,000 batch history slots. Direct uploads keep their slots after completion. An initial folder import frees its slot when Koinon confirms publication. | Ask the administrator to inspect batch history. Reconcile any folder imports awaiting confirmation. If completed direct uploads account for all slots, waiting for workers or raising the retained-item limit leaves this limit in place. |
| `BULK_RETAINED_ITEM_LIMIT` | Each file admitted in a new batch counts once. Direct uploads and failed imports both count. The installation default is 100,000 retained items per tenant. | Ask the deployment administrator to review storage and database capacity before raising the item limit. Resume the existing synchronization after capacity is available. |

For example, when Koinon confirms a newly imported workbook, the next file can
use its batch slot. The workbook still counts as one retained item, and its
reserved bytes still count toward the tenant's staging budget. Replaying the
same batch preserves its original item count.

To inspect one tenant, run the following command in the deployment environment
with `KOINON_MIGRATION_DATABASE_URL` configured for the migration administrator.
Set `TENANT_ID` to the tenant shown in the synchronization record.

```bash
python deploy/provision_roles.py --intake-capacity-status "$TENANT_ID"
```

The JSON response reports outstanding batches, retained items, the item limit,
and reserved bytes. The installation uses one item limit for every tenant.
After reviewing the requested increase, set `RETAINED_ITEM_LIMIT` to the new
positive item count and `CHANGE_REASON` to the reason for the change.

```bash
python deploy/provision_roles.py --intake-retained-item-limit "$RETAINED_ITEM_LIMIT" --reason "$CHANGE_REASON"
```

## Independent query worker

The [query-batch lifecycle](../guides/bulk-queries.md) uses primary manifests and native structured query-operation receipts rather than file staging. It has its own disabled-by-default `koinon.knowledge.bulk.query_worker_enabled` switch and native entry point `python -m koinon.knowledge.bulk_queries.worker`. File intake uses `koinon.knowledge.bulk.worker_enabled` or the dedicated `python -m koinon.knowledge.bulk.worker` entry point. The general job worker claims neither kind.

Both workers share the configured global/per-tenant concurrency budgets, native lease generation checks, owned-child kernel deadline and cleanup reserve. An expired lease does not authorize replay of an admitted unknown query. Preserve native markers and result objects alongside the primary database. Apply the reviewed primary and structured additive migrations and narrow role grants before enabling either worker; clients cannot enable workers or choose deployment credentials through a batch request.
