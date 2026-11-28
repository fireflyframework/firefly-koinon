# Worker roles and scaling

Deploy the same reviewed backend artifact as separate HTTP and worker services. Start HTTP replicas with `python -m koinon.serve` and worker replicas with `python -m koinon.worker`. The API role is the default. If setting `KOINON_PROCESS_ROLE` explicitly, set `api` or `worker` for that process rather than in a shared environment file. A conflicting entrypoint or native scheduler override fails startup.

The complete worker enables native scheduling and runs conversation generation, index jobs, attachment extraction and cleanup, corporate profile synchronization, document ingestion, structured ingestion, callback delivery and retention. API replicas do not run these consumers. Workers do not construct the HTTP application, register controllers or enable MCP session storage. Keep `koinon.knowledge.enabled` true for native knowledge operations; compatibility HTTP exposure is independently controlled by `koinon.legacy.enabled`.

## Durable execution and shutdown

Document and structured workers discover pending or expired jobs from their named control datasource every second, then claim and process one job per domain. Delivery does not depend on an in-process notification reaching another replica. The worker reuses persisted inputs and existing native pipelines. It restores only server-captured canonical identity, originating credential ID, source scope and exact model-selection revisions. It checks current native authorization before opening models and before committing stage output. It never stores a bearer token in execution context. Historical jobs lacking provable context fail with an explicit unresolved-authority result; they do not acquire a broader service identity.

Claims use existing attempt and start-time generations. Every stage transaction and terminal update verifies the generation, scope and lease. Structured callback rows reserve a distinct delivery generation before the claim transaction exits. Only the current reservation can send or settle a retry. Current job identity and originating credential must still authorize delivery. Document webhooks retain their existing best-effort delivery semantics and check current authority and attempt ownership immediately before sending. These checks fence a stale worker after another replica reclaims its job.

On `SIGTERM` or `SIGINT`, stop claiming work, allow a bounded drain and then cancel remaining work before closing shared resources. Use a platform termination grace longer than the configured drain and retain a finite hard termination deadline. A killed process may leave an unknown remote outcome; do not describe callback delivery as exactly once. Expired claims are recoverable and stale finalizers cannot overwrite a replacement attempt.

## Investigating a failed conversation

Use the conversation run identifier to correlate its recorded status with worker logs. A failed knowledge tool emits `Knowledge tool failed` with the run identifier, tool-call identifier and tool name. A failure in the surrounding execution emits `Conversation execution failed` with the same run identifier.

The diagnostic contains exception types and the module, function and line where they occurred. It retains at most eight related exceptions and four frames per exception. Exception messages, local variables, source text, file paths, questions and provider credentials are excluded. The conversation keeps its existing failure or cancellation state; recording a diagnostic does not retry a tool or publish an answer. Read these logs through your deployment's restricted operations access and check the corresponding source revision before interpreting line numbers.

## Capacity and demand

### Investigating slow responses

Measure a complete user action before changing concurrency. Opening an already recorded tool result should not generate another model answer. Its cost comes from authentication, current source and permission checks, reading the saved result, and rendering it. Compare the API request duration with the browser's loading state to separate server latency from rendering. An open SSE request has a deliberately long lifetime; its total HTTP duration alone does not measure the delay before the first useful event.

For a new answer, use the run's admission time, recorded tool activity, first published message event and terminal event. These separate queue wait, knowledge retrieval, model work and final publication. Record p50 and p95 durations with realistic concurrent users, alongside throughput and errors. Also inspect oldest queue age, pool checkout waits, SQL counts, event-loop responsiveness, worker CPU and memory, and provider throttling. Preserve provenance and the final authorization check during performance testing. Answer Audit checks ownership, selected assets and originating credentials before resolving sources, rechecks originating authority afterwards, and validates conversation memory once at the final output boundary against the captured run sequence. It does not repeat that complete memory validation in each preliminary origin check.

Increasing `worker_concurrency` alone cannot overcome a smaller `worker_capacity`. Likewise, more API replicas cannot speed up a query that repeats hundreds of unnecessary database reads. First remove repeated work within each consistent read, then test a bounded increase in consumers or replicas against the same workload. Include simultaneous audit reads, chat streams and document intake. Verify cancellation, permission revocation, lease recovery and connection release, as well as response time. Keep ingestion memory and scratch limits in the capacity calculation when it shares workers with chat.

### Setting capacity limits

Keep at least one worker initially, including during periods with no interactive demand, so periodic profile and retention work continues. Scale API replicas from HTTP demand independently. Tune worker demand targets and replica limits using measured queue age, model latency, provider limits and database saturation.

The internal typed `WorkerBacklog.snapshot()` observation returns bounded counts for eleven queues: conversation, index, attachment, profile, document ingestion, structured ingestion, callback, communications, bulk intake, bulk read-only queries and source folder synchronization. Each includes ready, active, retry, oldest ready age and declared per-replica capacity. Demand is ready plus active work, including jobs waiting for a provider. A missing datasource reports unavailable rather than an empty queue. No identifiers, prompts, source contents or credentials are returned, and this observation adds no public route or grant.

Native Pyfly `Bulkhead` instances back process admission. By default, one shared worker budget applies. `koinon.operations.admission.worker_capacity` defaults to **1** root heavy operation across conversation, index, attachment, profile, document ingestion, structured ingestion, callback delivery, communications, folder synchronization, and bulk intake/query supervision. A worker acquires capacity before claiming a lease or loading its job payload and keeps it through execution and settlement. Waiting does not increment attempts or spend a lease. Admission is FIFO with at most `max_waiters` (default 64) and `wait_timeout_seconds` (default 30); a full or timed-out wait leaves durable work unclaimed. Shutdown rejects waiting and new roots while active work drains. Nested calls reuse their live root reservation; detached calls cannot reuse it after that root exits.

With reserved conversation capacity disabled, a worker capacity of 1 applies to each process: two worker replicas can admit two root operations. Shared database claim quotas may impose a lower limit for a particular queue.

### Reserving capacity for conversations

A conversation waiting for a model retains its admission permit. With one shared permit, it also delays ingestion, indexing and communications. To separate those root workloads, set `koinon.operations.admission.conversation_capacity` to a positive integer from 1 through 16. Zero, the default, retains the shared budget for existing deployments. A positive value reserves a separate conversation pool; other worker roots continue to use `worker_capacity`. Idle reserved capacity is not borrowed by ingestion, so increasing chat capacity does not increase the number of concurrent ingestion roots.

Set the number of conversation consumers as well. For example, this configuration allows two conversation roots and one background root in each worker process:

```yaml
koinon:
  operations:
    worker_concurrency: 2
    admission:
      worker_capacity: 1
      conversation_capacity: 2
      api_capacity: 1
      max_waiters: 64
      wait_timeout_seconds: 30
```

The example is a concurrency policy, not a validated memory size or throughput promise. Conversations can themselves run memory-intensive queries and nested tools. Size for both reserved conversations and background work at once. Nested work retains its original root permit, including through child drain; a nested tool does not acquire an additional root slot. Root admission happens before queue claims. Each pool keeps its own FIFO wait queue, bounded by `max_waiters` and the admission timeout. Shutdown closes both worker pools and drains existing roots; API admission remains independent.

Worker observations report conversation capacity as the smaller of consumer count and reserved slots. Other queues retain their background limits. `process_capacity` and System information's worker capacity report the sum of the background and reserved conversation budgets. When reservations are disabled, they report the original shared limit. Multiply the total by replicas and deployment overlap when planning database, memory and provider capacity. The counts-only scaler still observes ready and active jobs across all queues; qualify its target against the selected budgets rather than assuming every queue has interchangeable capacity.

API and MCP native model-bound operations use a separate `koinon.operations.admission.api_capacity`, also defaulting to 1. Conversation consumer concurrency still uses `koinon.operations.worker_concurrency` (1 through 16). Index and attachment each process one job at a time, profile synchronization up to two, and durable ingestion one per domain. Managed callbacks claim and deliver one admitted row at a time, with a bounded number of rows visited per poll. The effective capacity for any queue is bounded by both its own limit and its admission pool. `WorkerBacklog.snapshot()` reports total `process_capacity` separately; do not sum per-queue capacities.

These limits count root operations, not bytes or every nested provider request. A single operation can contain bounded native parallel subtasks. File limits, parser subprocess limits, DuckDB settings, object prefetch and concurrent HTTP request bodies require their own bounds and measured sizing. Periodic retention and reconciliation remain separate maintenance. A capacity of 1 does not guarantee a 1 GiB memory footprint or qualify an instance size. Multiple queues may use the same provider, and aggregate provider demand grows with the replica count; there is no distributed provider quota. Set replica maxima and provider limits accordingly. Including active work avoids a false zero metric but does not guarantee that a platform retains every busy replica; graceful drain and fencing remain necessary.

### Configure bulk supervisors and their children

Enable file intake with `PYFLY_KOINON_KNOWLEDGE_BULK_WORKER_ENABLED=true` and read-only query execution with
`PYFLY_KOINON_KNOWLEDGE_BULK_QUERY_WORKER_ENABLED=true` on the workers responsible for each queue. Both
default to false. Each supervisor obtains a process permit, claims a database lease, and starts a child
for that item, worker ID, and attempt. It holds its permit until the child exits and drains. The child
uses the internal `claimed` role. It runs only the claimed operation and starts no HTTP listener, scheduler, bulk consumer, or MCP session.

For a production installation with answer proofs enabled:

1. Apply the migrations and provision the three distinct primary database logins. The API uses
   `koinon_catalog`, the worker or standalone supervisor uses `koinon_answer_publisher`, and the
   child uses `koinon_bulk_executor` by default. Supply ordinary Canon and Structured logins for
   native work. On startup the child checks both database connections and their configured read
   replicas. Each must be a direct, isolated login without superuser, role memberships, row-security
   bypass, database or schema creation, or ownership of persistent database objects.
   The executor can finish its claimed work. Proof sealing belongs to the publisher.
2. In the supervisor's private configuration, set `KOINON_CLAIMED_DATABASE_URL` to the executor's
   connection secret. If you provisioned a different executor name, set `KOINON_CLAIMED_DATABASE_ROLE`
   to the same login. The provisioner also needs those settings when applying and checking grants.
3. If the supervisor uses `KOINON_CONFIG_FILE`, supply a separate child profile through
   `KOINON_CLAIMED_CONFIG_FILE` or `koinon.process.claimed_config_file`. Give that profile only the
   runtime settings and scoped connections required for execution. Keep the publisher login, connector
   vault key, provider registrations, identity-provider client secret, and MCP OAuth 2.0 encryption key in
   their owning services. Restart the supervisor to pick up changed credentials or configuration.
4. If startup reports an executor identity or permission mismatch, compare the configured login with
   the provisioned grants before resuming intake. Give each
   process its designated profile when restoring service. For a rollback, drain claimed work,
   stop the supervisors, then revoke the executor's login.

The supervisor and its claimed child run under the same OS account. The subprocess receives its
own database login and a filtered environment. Treat the installed parsers and worker code as
trusted code running with that account's filesystem permissions. The folder verifier and the
provider observer use separate Linux accounts and authenticate their Unix-socket peers. Install
both units and verify their readiness as described in `deploy/production/folder-verifier.md`
in the release checkout before resuming a previously populated folder.

Before enabling synchronized-folder ingestion, run a complete connected-folder publication with
the configured deployment identities. Verify that a revoked Drive or SharePoint grant stops
publication and that an authorized file reaches its destination. A local upload exercises a
different authorization path. Keep the connector vault key out of the claimed profile during
this check.

MCP clients authenticate at the API. Configure their scoped bearer tokens or OAuth 2.0 clients separately
from database identities used by workers. See [MCP authentication](mcp-authentication.md) and the
[client qualification results](qualification.md).

### Follow a folder check across worker restarts

Each approved mixed-folder synchronization has its own saved position in the provider's change history. Google Drive supplies a start token before the worker lists the selected folder. The worker then checks for changes made during that listing. For SharePoint and OneDrive, the worker begins with a Microsoft Graph delta inventory and applies the folder selection. After the initial inventory, later checks resume from the saved position. An unchanged folder can complete a check without another folder listing or file download.

PostgreSQL stores encrypted checkpoints and records which changes still need processing. A replacement worker can continue from that state. If the provider expires the saved position, the worker starts a new inventory and reconciles it with the previous one. Let recovery finish before interpreting missing files. An incomplete page or a worker restart alone does not establish that a file left the folder.

Use **Run history** to follow the active run. A completed check can find files that still need attention. Use **Last successful synchronization** to find the last successful outcome, then inspect individual file results. See [the folder synchronization guide](../guides/user-journeys.md#follow-later-changes-and-recover-a-file). The [qualification record](qualification.md) distinguishes Microsoft Graph simulator coverage from hosted Microsoft account and transport checks.

### Measure Google Drive capacity for a folder sync

Use a dedicated test folder with the file types and folder depth you expect in production.
Include workbooks with a representative number of worksheets. Koinon checks that the
file and its folder are still accessible before publishing. A file under a deeper path can
require more metadata requests even when its contents and size stay the same.

1. Run the initial sync, edit a workbook, wait for the scheduled sync, then run one unchanged
   check. Use **Run history** to record each interval and the number of files published.
2. For each interval, measure Drive API usage for the same project and account. Account for
   other traffic. Count file metadata reads, change-feed and listing requests, downloads, and
   retries separately. Record quota consumption in the units used by each applicable limit.
3. For imports and edits, divide the quota consumed by the number of files published.
   Record the cost of an unchanged check per run. Include that cost when sizing the schedule.
4. Compare the expected peak mix of imports, edits, and unchanged checks with the available
   per-user and project budgets. Leave room for other clients and retries. Increase worker
   concurrency only while the queue drains faster and throttling stays within your budget.

### Size bulk workers with a repeatable workload

File intake and read-only queries share database limits across replicas. The defaults allow eight
active leases globally and two per organization. Four replicas serving a single organization can
therefore use at most two of those leases. Check the per-organization limit and the number of
organizations with ready work before adding replicas.

Each queue rotates among eligible organizations. A file supervisor can skip a locked batch or item
and claim work for another organization. Query supervisors use their own rotation. Reserve capacity
for both kinds of supervisor when both queues have latency targets. The shared lease limit alone
does not allocate a minimum share to either queue.

Apply the worker fairness migration before rolling out the supervisors. It creates the queue indexes
concurrently and preserves configured quotas. On a local PostgreSQL queue with 100,000 jobs, median
claim time fell from 249 ms to 9 ms. With another 100,000 idle organizations the median fell from
241 ms to 8 ms. These measurements cover selecting and claiming work. Measure parsing, storage and
embedding separately when sizing a deployment.

Apply the claimed embedding-history migration to the primary database and rerun role provisioning
before starting restricted file executors. On first ingestion, the executor checks whether the
selected embedding configuration conflicts with a previous one under its current job lease.
The executor needs no access to raw audit events.

Configure the workspace search index before enabling ingestion. The document worker writes vectors
in the document transaction. The index provisioner builds the physical search index separately,
so two organizations publishing their first files can progress concurrently.

Two local runs each drained 120 prequeued Word documents of 36,702 bytes across two organizations,
with deterministic local embeddings. Each document produced one native version on its first attempt.

| Warm executors | Documents per second | Combined peak worker memory | Processing p95 |
| --- | ---: | ---: | ---: |
| 2 | 5.08–5.41 | 691–694 MiB | 0.46–0.47 s |
| 4 | 5.61–5.76 | 1,375–1,378 MiB | 0.67–0.75 s |

In a subsequent run after separating index creation from document commits, two workers processed
120 files at 5.75 documents/s using 690 MiB, and four reached 6.19 documents/s using 1,384 MiB.
With two workers and four successive arrivals of 20 files, each new group started uploading while
19 earlier documents were outstanding. All 80 finished in one attempt with one version each.
Extending the run to 50 groups produced 1,000 matching Canon receipts in 250 seconds
(4.00 files/s). The p95 time from submission to completion was 8.63 seconds.
The client retried batch admission 67 times. Each admitted file needed one processing attempt.

The warm runs used a privileged PostgreSQL fixture login and prestarted executors on the same ARM64 Mac.
Two separate recovery checks launched fresh executors with restricted database credentials.
Recovering a previously committed file took 4.19 seconds and peaked at 353 MiB. Recovering a
query took 7.83 seconds and peaked at 351 MiB. Each measurement covers one process from launch
to exit. Measure sustained throughput with the deployed credentials, representative files, external
model latency, OCR and continuously arriving jobs on the target deployment. See the [qualification record](qualification.md).

To repeat the study, use the backend test environment and the private PostgreSQL and Blob fixtures
from the product CI job. From `backend/`, inside that fixture environment, run:

```bash
KOINON_WORKER_LOAD_STUDY=1 python -m pytest -q -s tests/knowledge/bulk/test_worker_load_postgres.py
```

If a bulk client receives `BULK_BATCH_LIMIT`, wait for an active batch to settle before
retrying its creation with the same idempotency key. A busy catalog writer can also delay
admission. If the server exhausts its short retries, it returns `BULK_ADMISSION_BUSY`
(HTTP 503). Retry the same manifest and key after a bounded backoff.

The arrivals case uses four successive groups of 20 documents by default. Set
`KOINON_WORKER_LOAD_BATCHES` to an integer from 2 to 50 to vary the sustained workload.

On a non-root Linux runner with Docker access, use `tools/ci/run-bulk-private-linux.sh` from the
source checkout to create the fixtures. Pass the test command as arguments and export the opt-in
variable in the caller’s environment.
Look for `KOINON_WORKER_LOAD` records in the output. Compare throughput, peak worker-tree memory,
processing p95, and submit-to-completion p95. Verify one completion and one native version per
admitted document. A growing oldest-ready age alongside steady throughput means arrivals are
outpacing completions. Check per-organization quotas, database waits, provider throttling, and
[parser memory and scratch limits](ingestion-resources.md) before raising the replica maximum.

If a worker stops after native execution begins, look up the original batch and attempt. Preserve
the staged original, native receipt, and recorded version. An unknown outcome can leave the item
`reconciling`. Follow [durable bulk recovery](durable-bulk.md) before repeating the operation.

### Interpret queue demand

Bulk demand includes due queued jobs, strictly expired running leases, and live running jobs. Exhausted attempts and expired query batches still require a claim to settle their terminal state. Live running jobs remain demand even after cancellation until their lease ends. Per-database `koinon.knowledge.bulk.max_workers_global` and per-tenant quotas still bound claims across all replicas. A global limit of one serializes bulk execution even when the autoscaler adds replicas; choose limits together with replica bounds, database connections, CPU and provider budgets.

For folder synchronization, the worker counts a scheduled or manually started run once its durable job is due. An unexpired processing lease keeps a running job visible. An expired lease becomes ready again when a retry remains. A completed run and a job waiting for a future retry contribute no ready demand. One source worker handles one claimed run at a time per replica. Additional replicas can process independent runs. A folder containing many files still begins with a single synchronization run.

For a PostgreSQL autoscaler, grant only a reviewed counts-only observation or restricted function. Query the primary, document-control and structured-control datasources separately when they are different databases. Do not grant raw job or private execution-envelope reads to the scaler. When a deployment deliberately shares one physical database, an operator may expose a fixed-search-path counts function over the actual queue tables. Use the separate [counts-only PostgreSQL installer](worker-autoscaler.md) after migrations. Different physical databases require a bounded external aggregate strategy; the installer rejects that topology.

SQL sessions, durable object storage and accepted private attachment storage must be shared across replicas. Process-local scratch storage must survive no longer than its job and must not be the durable source of queued bytes. Follow [Production deployment](production.md), [Storage configuration](storage-configuration.md) and [Backup and recovery](backup-restore.md). Source and SQLite tests do not qualify PostgreSQL lock behavior, installed artifacts, a live provider or a managed rolling deployment.

Copyright 2026 Firefly Software Foundation. Licensed under Apache-2.0. Made with <3.
