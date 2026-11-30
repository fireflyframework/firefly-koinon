# Qualification and remaining work

The [26.11.12 release notes](../releases/26.11.12.md) describe the current package versions and requirements. This page retains the detailed qualification history, including the [earlier release record](../releases/26.10.0-alpha.1.md), and separates it from checks on the owned management environment. Passing an isolated test does not deploy that change or qualify an external client.

## Folder synchronization and Chroma, November 27, 2026

Candidate `81b0a539` synchronized three files from a designated Google Drive test folder
using read-only access. One recursive mapping published the PDF and Word document to Canon
and the workbook in a subfolder to Structured. The sync reported `changes_applied`.
Each published digest matched the corresponding test file. Reading each retained MinIO
object by its exact version returned the same bytes, and all three originals had legal holds.

On `598abd1d`, the worker synchronized the same three files from the same folder.
It downloaded each original once and made 645 file metadata requests, down from
681 on `81b0a539`. The three retained versions again matched the source bytes and
had legal holds. Those counts cover the worker during the initial import. Setup
and review make additional Drive requests.

A separate live Drive test on `81b0a539` edited one workbook after its first
import. The scheduler picked up the edit and changed the stored cell from 12 to 19
in the original table. A subsequent manual check reported `no_changes` and preserved
the snapshot. The destination still held one table and one asset. Both retained
versions matched the workbook bytes and had legal holds. Across those three runs,
the worker made 846 file metadata requests and two downloads. To size an actual
deployment, [measure Drive quota consumption for your folders](workers.md#measure-google-drive-capacity-for-a-folder-sync).

The folder-recovery wizard passed in Chromium against PostgreSQL and MinIO. After the
browser lost the response to a verification request, refreshing recovered the same
verification. Approval kept the mapping paused.

The Chroma product suite passed all 11 cases on each local Docker architecture, including
publishing a PDF and workbook from one folder. ARM64 ran natively and AMD64 under
emulation. A further 21 operational checks per architecture restored a backup, rolled back to the original volume, and
delivered collection-unavailable and low-disk alerts to a test receiver. Production
qualification still requires the two native GitHub runner deployments with dedicated volumes.

On November 27, Trivy reported 55 distinct advisories per architecture across the rebuilt Chroma server and its Rust build evidence. The scan of the slim nginx ingress reported zero matches across 30 Alpine packages on each architecture. The previous image pair had 85 distinct advisories with the same scanner database. The rebuild updated the linked Debian C library and removed unused nginx modules.

The server scan includes its embedded Rust lockfile. The separate scan of that lockfile repeats 21 matches across 18 advisories. Compiler records place nine matches in target artifacts, three in build-host artifacts, and nine only in the workspace lockfile. The critical ZIP advisory appears in the build-host and workspace groups. One high-severity match involves a TLS library in a target artifact. The reference server profile does not enable certificate revocation list processing. Native runner qualification and security review of the resulting image digests remain pending.

The desktop MCP bridge and its MCPB 2.1.2 manifest validator now resolve to Zod 4.6.6.
The version override applies to this packager release. A clean build passed all 48 tests,
including relocation and manifest validation. Both archive checksums matched, and
`npm audit` reported zero known vulnerabilities in this lockfile.

## Canon permissions and Java SDK consumers, November 27, 2026

On PostgreSQL with SCRAM password authentication, 17 Canon reader tests passed.
They cover permission checks against the recorded source, resumed reads of an adopted
document and the retained read routes. The restricted reader authenticated with its
own disposable credential.

Maven installed the Canon and Structured SDKs built from source into a private local
repository. Three separate consumer builds ran their integration tests against those
artifacts. CycloneDX included test dependencies in each inventory. OSV checked every
reported Maven package and version against its advisory data.

| Consumer | Tests passed | Inventory components | Distinct Maven package/version pairs | Known vulnerabilities |
| --- | ---: | ---: | ---: | ---: |
| Canon synchronous | 1 | 60 | 60 | 0 |
| Canon reactive | 1 | 99 | 95 | 0 |
| Structured | 2 | 79 | 75 | 0 |

To repeat a scan, install the SDK with Maven and run the following commands in its
`consumer-test` directory using the same local Maven repository. Add `-Preactive`
to the Maven command for the reactive Canon consumer.

```sh
mvn verify org.cyclonedx:cyclonedx-maven-plugin:2.9.1:makeBom \
  -DfailIfNoTests=true -DincludeTestScope=true -DoutputName=consumer.cdx -DoutputFormat=json
osv-scanner scan source -L target/consumer.cdx.json --all-packages
```

For a prepublication scan, point OSV at a Maven registry that serves the two SDK
POMs built from the candidate and the POMs of their dependencies. Run this from
the repository root with the registry URL in `KOINON_QUALIFICATION_MAVEN_URL`.

```bash
osv-scanner scan source -r --data-source native \
  --maven-registry "${KOINON_QUALIFICATION_MAVEN_URL:?Set the candidate registry URL}" \
  --all-packages --format json .
```

On November 28, the recursive scan of candidate `ebb2d072` used a loopback
registry. Both served SDK POMs matched the source files byte for byte, and
the registry resolved every requested metadata path.
OSV returned zero known advisories across 2,412 package entries in 26 source
records. This count includes repeated packages. OSV filtered 17 local or
unscannable entries and warned about the source distribution of `ghp-import`.
Its installed wheel requires `python-dateutil`, which the report includes at the
installed version. Keep the three CycloneDX inventories with this evidence to
cover Maven profiles, including the reactive Canon consumer. The default
public-registry scan still reports extraction errors for the unpublished SDKs.

### Review incomplete source scans

Keep the repository scan report with the candidate commit and scanner versions.
If a scanner reports a parse error or a timeout, record the affected file even
when the findings list is empty. The November 27 review used these additional
checks for six inputs.

| Affected input | Additional check | Result |
| --- | --- | --- |
| Three Angular templates | Build the workbench and viewer, use the source maps to identify the emitted modules, and scan those modules. | Semgrep completed on both modules with zero findings. |
| Chroma Dockerfile and Structured Gradle wrapper | Check shell syntax and run ShellCheck on the wrapper, the Dockerfile shell commands, and the four scripts the image build uses. | All 14 inputs parsed. ShellCheck reported only informational and style diagnostics. |
| Java SDK generator | Run Semgrep on `tools/sdk/generate_java_api.py` in isolation and inspect its rule timing data. | The scan reported zero findings. The boto3 hardcoded-token rule timed out during data flow analysis. A separate review found that the generator reads a local contract and writes Java files without using boto3. Automated coverage for that rule remains incomplete. |

Keep the original errors alongside these results so the release reviewer can
assess the remaining coverage. For Gitleaks, retain the repository configuration
with the report. Its fixture exceptions match a specific path and literal.

## Answers from PDFs and tables

A local browser qualification used the same `qwen2.5:7b` model on CPU and Metal.
The following results cover the November 27 integration worktree. Timing is for one
request on the Metal test machine. It is unsuitable for estimating production capacity.

| User action | Observed result |
| --- | --- |
| Ask for one fact from each of two PDFs using retrieval-augmented generation (RAG). | Both facts were correct. The two citations opened page 1 of their respective PDFs. The answer took 20.11 seconds. |
| Ask a literal question about one PDF using recursive language model (RLM) analysis. | The answer cited its source and recorded a complete source manifest in 7.91 seconds with the default analysis budget. |
| Ask for a monthly sum from an ingested CSV in natural language. | Structured returned 72 with the table snapshot used for the calculation in 15.8 seconds. |
| Run the equivalent read-only SQL through the primary API. | The default workspace policy denied it. Enabling direct SQL in the test workspace returned 72 against the same snapshot in 95 milliseconds. Restoring the previous policy denied the next request. |

The SQL test configured its disposable workspace through the native workspace service.
The authorization check used the primary API with the legacy routes disabled.

With the default analysis budget, the two-PDF RLM run returned
`EVIDENCE_PROVENANCE_REQUIRED`. Its source manifest was incomplete, so Koinon
withheld both the answer and its citations. In a separate test, adding amounts
quoted in two PDFs lacked the verified numerical evidence required to release
a total. The successful CSV calculation used typed rows and a recorded table
version.

### Candidate check on November 28

On candidate `ebb2d072`, the same local model returned both PDF facts using
RAG. Both citations opened the original page. Structured returned 72 for the
CSV sum and identified the table snapshot. After the administrator removed
the reader’s membership, the API denied the same citation, the existing chat
history, a new request in the existing conversation, and creation of a new
conversation (HTTP 403 in all four cases).

With the default analysis settings, RLM withheld answers for both the
single-PDF and two-PDF questions. Neither result had a complete source
manifest. A separate repeat of the single-PDF test recorded a syntax error
on consecutive model actions. The original two runs did not record the
individual actions needed to attribute their failures to the same cause.

## Installed assistant clients

On candidate `1a6e946b`, a local test synchronized a PDF and exercised these clients
against the running koinon MCP server with a workspace-scoped personal token.

| Client | Connection exercised |
| --- | --- |
| Codex CLI 0.167.2 | App server over Streamable HTTP |
| Claude Code 2.1.331 | Streamable HTTP, and a separate run through the packaged desktop bridge |
| Gemini CLI 0.70.0 | Headless CLI over Streamable HTTP, and a separate run with its bundled MCP client |

Each of the five runs retrieved the synchronized PDF with its Canon version. Removing
source access returned zero hits and citations. Restoring access recovered the same
version. Revoking the personal token then returned HTTP 401 in the existing session.
A local model fixture supplied the tool calls. Hosted account linking and tool use in
ChatGPT, Claude, and Grok still require a reachable HTTPS installation and user consent.

## Integration candidate, November 21, 2026

The installed Codex client retrieved a PDF published by a folder sync and cited the version
that Canon indexed. The same session returned zero hits and citations when the provider
withdrew access and recovered the PDF when access returned. These checks used local
Google Drive and Microsoft Graph API fixtures for Drive, SharePoint, and OneDrive.

A separate Drive fixture exercised the API and file executor with distinct credentials against
the same versioned MinIO document store. The test verified four Canon object versions under
compliance retention, checked the separately retained source PDF against its digest, and
repeated the permission change through Codex.

On candidate `9fc55e56`, a read-only Google Drive connection supplied a PDF from
a designated folder in the user's personal Drive. The worker retained the original in versioned MinIO
and the installed Codex client retrieved a citation for the same Canon version.
This live check covered the account's existing grant and a successful read.

Two additional clients exercised the permission change against a local SharePoint
API simulator. Claude Code 2.1.329 used its native HTTP transport. Gemini CLI
0.70.0 used the MCP client from its installed bundle. Each retrieved the synchronized
PDF, returned zero hits and citations after access was withdrawn, and retrieved the
same version after access was restored. Model responses were controlled locally.
Hosted model sessions and permission changes on a live Microsoft tenant still
require separate qualification.

A local storage recovery test wrote a version through Canon, wrote a newer version
at the same key, and replaced the MinIO container. A fresh Canon adapter using the
same persistent volume and installation identity retrieved the original bytes by
version and verified their compliance retention. The newer version remained current.

A scheduler test on PostgreSQL measured how long a healthy folder waited behind
ten handlers that timed out. With four concurrent handlers and the configured
30-second delay between ticks, the eleventh folder started after 375 seconds.
Its simulated 110-second handler finished after 485 seconds. These timings cover
scheduling and timeouts with a controlled handler.

A recursive folder test used the Google Drive API simulator, restricted PostgreSQL
roles and versioned MinIO. The review showed a PDF at the root, a workbook in an
included subfolder and a skipped binary. The first run published the PDF and workbook
and reported the unsupported format. The next run read the change feed and published
a newly added PDF in the included subfolder. A workbook added to an excluded
subfolder stayed out of the destination.

Two local runs exercised the same 1,025-file folder on candidate `9fc55e56`.
One stopped after 664 files when the fixture reached its limit of 2,060 worker
iterations. The cause remains open. A diagnostic replay on the same commit
completed publication in 87 minutes 13 seconds. The test finished in 87 minutes
33 seconds after checking every file's destination receipt, native version,
table count, retained bytes and MinIO legal hold. All 1,025 object versions were
distinct. This replay measured CSV and workbook publication from a simulated
provider. The paused-folder verification, review and apply timings below come
from separate runs.

On `069f7e85`, the simulator published all 1,025 files on their first attempt in
78 minutes 16 seconds. The test then verified every retained version and its legal
hold, checked 1,282 table receipts, and reviewed and reapplied the paused mapping
without changing its baseline. The complete run took 101 minutes 11 seconds.
The worker source was identical on `81b0a539`. These timings measure one simulated
tenant with local storage. Live Drive request counts are reported above.

On November 28, the same local workload published 1,025 files in 89 minutes
51 seconds. Verification took 21 minutes 32 seconds. A second application of
the approved mapping returned the same receipt. The test matched all 1,025
verified file identities to their destination records. After those checks
passed, Docker reported an error removing the temporary MinIO image. The test
runner recorded a teardown error.

| Component | Verified locally | Production status |
| --- | --- | --- |
| Folder synchronization | With restricted PostgreSQL roles and versioned MinIO, the public API accepted a folder containing a PDF and a workbook and queued a single sync. After a worker shutdown and API restart, replaying the operations returned the same receipts and run ID. Without a ready worker, the review remained available and no run started. When the worker clock was one minute ahead of PostgreSQL, renaming a source file preserved its catalog identity. The synchronization wizard and run history passed 47 Chromium journeys. | The same folder also published and replaced a document in a TLS-protected Chroma index on local Linux ARM64. Both the provider revision and the processing revision matched the stored generation after restart. The separate 1,025-file conversion is documented below. Native GitHub reference runs remain pending. |
| Resuming a paused folder | With restricted PostgreSQL roles and versioned MinIO, the first scan preserved an unchanged workbook or updated both worksheets when the source values changed. A separate reader test checked current access after resuming. It denied reads after source access disappeared or the destination snapshot changed. | The tests used a simulated Drive provider and one workbook per folder. Large-folder verification and live provider authorization require separate evidence. |
| Folder admission and verification under load | The worker resumed at its saved position after each batch acknowledgement and respected the default limit of two active batches per subject. The five-workbook regression passed. A second run used a simulated Drive folder with one existing and 31 new two-sheet workbooks on one page. Three restricted PostgreSQL roles and versioned MinIO processed all 32 files. Admission and processing of the 31 arrivals took 463.3 seconds. The verifier confirmed 32 distinct retained versions and 32 matching destination records in 50.5 seconds. Review took 2.44 seconds and apply took 2.35 seconds. Repeating the request preserved the result and the folder remained paused. | On November 21, a separate test on revision 0097 published and verified five distinct CSV and XLSX files with versioned MinIO, then applied the reviewed configuration twice and confirmed the folder stayed paused. The 1,025-file CSV and workbook test also passed on a simulated Drive folder with PostgreSQL and versioned MinIO. Publication took 92 minutes and verification took 21 minutes 26 seconds. The verifier recorded 1,025 distinct file hashes and matched each receipt to the expected destination. Review and apply completed, and repeating apply preserved the result and left the folder paused. The repeat import on `7b14a8be` enumerated 11 provider pages. It published all 1,025 files in 99 minutes 33 seconds and verified their content and receipts in 21 minutes 31 seconds. The median response across 21 authenticated review pages fell from 15.42 seconds to 0.823 seconds. After restoring those records into a disposable database and applying the migrations for `c44718bd`, the review API returned every file ID exactly once across 21 pages. The median server response was 0.820 seconds and the slowest page took 0.964 seconds. These measurements cover one tenant with a simulated Drive provider. Background account cleanup logged 17 warnings during the repeat import and verification. This test did not measure how long cleanup takes under sustained load. |
| Retained storage recovery | With PostgreSQL and versioned MinIO, a worker resumed the same folder sync after a temporary outage. When MinIO stored an object but its reply was lost, the worker verified the stored version before publishing. All eight recovery cases passed, including a changed storage destination and revoked access. | A persistent outage exhausted the configured three attempts in this test. Operators must resolve the storage error before relying on the affected files. Verify the retention and recovery settings on the production object store. |
| Folder intake capacity | On PostgreSQL revision 0097, confirming the initial publication of a folder file freed its outstanding batch slot and preserved its retained-item charge. Upgrading a populated database preserved the receipts for a document and a replaced dataset. A file awaiting confirmation and a batch with an open recovery both continued to count against the limit. Concurrent admissions respected the tenant limit. Replaying a confirmation preserved the counters. Restricted runtime roles could neither change the limit nor release another tenant’s batch. | The installation defaults to 100,000 retained items per tenant. Operators can inspect usage and audit a limit change using the [capacity commands](durable-bulk.md#diagnose-a-folder-intake-capacity-limit). |
| Changing an existing folder configuration | On PostgreSQL revision 0096, Chromium lost the response to an accepted verification. Refreshing twice recovered the same operation and its file result. Explicit approval changed the policy once. The folder stayed paused with its original sync run. A separate three-workbook test checked file visibility across pages and rejected expired cursors. | The mounted API used restricted database roles, versioned MinIO and a simulated Drive provider. With one retained workbook and 1,024 additional history records, applying a verified change avoided all four previous full scans. A destination rename kept the old policy paused. Older validations completed a full comparison. Independent review is pending. |
| Worker and verifier identities | On Linux ARM64, the worker, verifier and provider observer ran under three separate service accounts. Requests crossed both Unix sockets. Removing the worker’s socket group prevented the request from completing. | The test covered local transport and used fixture provider responses. Starting the installed systemd units and verifying real provider credentials require separate deployment checks. |
| Scheduled folder sync | A manual run imported a workbook from a real Google Drive folder. At the next scheduled check, the deployed worker reported no changes. The destination still held one table and one asset, and MinIO still held one version. The retained bytes and both destination rows matched the original workbook. A further check using the live My Drive change feed reported a completed incremental check. The table still contained the expected value of 23, with one catalog asset and one retained version. A separate PostgreSQL test restarted the worker with an overdue calendar and verified that it dispatched one run and advanced the next due time. | In a separate live Google Drive test, the calendar picked up a change from 19 to 23 in a previously imported workbook. The worker published the new cell value in the same table. The catalog contained one asset, and versioned MinIO retained both originals. This test used one synthetic workbook, a local deployment and controlled embeddings. |
| Changes during the first folder listing | On live Google My Drive, a workbook was added after the worker obtained its start token and before it received the empty folder listing. The changes feed recovered the workbook. Replacing it updated the quantity from 37 to 61 in the same table. MinIO retained both originals byte for byte. The next run resumed from the saved cursor, checked metadata and created no work or downloads. | The test used one synthetic workbook, local API controllers, a separate worker process, PostgreSQL, versioned MinIO, and controlled embeddings. The Microsoft Graph test scope is recorded below. |
| Drive and SharePoint feeds | A real Google Drive folder supplied four test downloads and a workbook update through its change feed. With PostgreSQL, versioned MinIO, and controlled embeddings, the sync worker retained and published a PDF and a workbook byte for byte. The published PDF contained the expected text and the workbook contained both expected rows, including the updated quantity. In a separate run, the HTTP API accepted review, apply, and sync with a deployed worker and both native writers enabled. Local Google Drive, OneDrive and SharePoint API simulators covered pagination over 101 files, selecting nested folders and detecting changed files. | With each Microsoft adapter, the deployed scheduler and worker applied an edit from 7 to 19 in cell B2 of a synthetic workbook. The table and catalog asset kept their IDs. Both source versions could be read back from MinIO byte for byte. A third sync kept the same table snapshot and retained versions. Each adapter made one delta request and checked folder metadata without listing children or downloading files. Reusing the connection pool reduced HTTP client creation from 193 to 71 for initial import and from 160 to 60 for replacement on each adapter. The import still made 389 Graph reads and the replacement made 323. Each downloaded the workbook once. These tests used a local Graph simulator, three PostgreSQL roles, and controlled embeddings. Live Microsoft sign-in, signed download redirects, and service throttling remain to be verified. |
| Replenished document queue | Two warm workers on local ARM64 processed 1,000 DOCX files for two organizations in 50 batches of 20. Every file finished in one processing attempt with one matching Canon version and receipt. The run took 250 seconds at 4.00 files/s. Peak combined worker memory was 729 MiB. The client retried admission 67 times. | The fixture used a privileged PostgreSQL 17.12 login, 36,702-byte files and deterministic local embeddings. Measure throughput and latency with deployed roles, representative files, OCR and external models on target hardware. |
| Cold executor recovery | A new restricted file process recovered a previously committed output in 4.19 seconds (353 MiB peak). A new restricted query process recovered its result in 7.83 seconds (351 MiB peak). | One observation per process on local ARM64, measured from launch to exit. Sustained ingestion with continuously arriving work requires separate qualification. |
| Warm bulk workers | With two organizations and twelve 36,702-byte Word files per run, one, two and four worker processes completed 2.96, 4.98 and 3.84 documents per second. Their combined peak memory was 343, 682 and 1,371 MiB. With 120 of the same files, two and four workers achieved 5.41 and 5.61 documents per second, used 691 and 1,378 MiB, and processed 95% of files within 0.46 and 0.75 seconds, respectively. Each input generated one native version in one attempt. | Local ARM64 Mac with 18 logical CPUs, 64 GiB RAM, PostgreSQL 17 and a deterministic 64-dimensional embedding. These timings cover a prefilled queue. Cold startup, external model latency, a continuously replenished queue and production-role throughput require separate measurements. |
| Bulk job assignment | On local PostgreSQL with 100,000 pending jobs, median claim time fell from 249 ms to 9 ms. A tenant with a small queue received a turn while another had a backlog. Both worker families skipped contended rows, and existing quotas survived an interrupted index migration. | Each queue rotates tenants independently. Capacity shared between files and queries depends on the deployed supervisors. |
| Restricted worker startup | On migrated PostgreSQL, normal file and query executors recovered native results. Startup rejected a Canon superuser, a Structured schema owner, a row-security bypass role, a role with group membership and a privileged read replica. | Freshly provisioned file executors also ingested a first PDF and recovered a retained PDF with live supervisor authorization. PostgreSQL denied direct audit reads and unrelated lease or configuration checks. For folder synchronization, configure Koinon, Canon, and Structured in one PostgreSQL database with distinct runtime roles. See the [migration guide](migrations.md). |
| Desktop OAuth consent | The packaged desktop bridge initiated PKCE with S256 against Koinon. A signed-in synthetic user selected a workspace and approved the request in Chromium. The bridge exchanged the code and fetched the selected workspace. Revoking the application in Koinon withheld the next read and removed the remote tools. | Local loopback deployment with a registered public client. Hosted sign-in and account linking still require verification for the advertised host. |
| MCP and assistant skills | The backend MCP suite passed 230 cases, including session limits, cross-replica revocation, OAuth and permissions. Claude Code 2.1.329 installed and enabled the repository skill in a fresh local profile. The installed CLI used a workspace-scoped personal token to browse, search an empty workspace, and fetch it by ID over loopback HTTP. After revocation, the same session repeated the fetch and received HTTP 401. A local model fixture supplied the tool calls. Codex CLI 0.167.2 installed and enabled the skills-only plugin in a clean profile. The installed instructions and workflow reference matched the catalog byte for byte. Over a loopback MCP connection, the CLI found the selected workspace by name with `koinon_browse`, searched an empty workspace with `koinon_search`, and fetched the workspace by ID with `koinon_fetch`. The CLI also located a cataloged document by name, fetched its metadata, and requested its processing status. The response reported no processing attempt or active index. Its personal access token was restricted to that workspace. Koinon returned the authorized workspace and rejected the next call with HTTP 401 after revocation. On Node 22.23.5 and 24.22.3, the packaged desktop bridge fetched the authorized workspace. After the personal access token was revoked, the same open bridge repeated the lookup. Koinon returned HTTP 401 and the bridge withheld the workspace. | Hosted account linking and tool invocation must be verified for each advertised client and deployment. |
| Gemini CLI | Gemini CLI 0.70.0 installed the extension and skill in a clean local profile. Its OAuth client discovered Koinon over TLS and completed browser consent with PKCE (S256). The installed CLI’s native MCP client used the issued token to fetch the selected workspace and search it. The search returned an empty result set. After revocation, Koinon returned HTTP 401 on the next tool call. In a separate command-line session, a local model fixture invoked browse, search, and fetch using a workspace-scoped personal token. The repeated fetch returned HTTP 401 after revocation. | The OAuth check used a local account and a registered loopback callback. Hosted Gemini account linking and search against a populated index require separate runs. |
| Assistant queue limits | On a restored PostgreSQL 17 database, two conversations submitted work at the same time for the same user. With a limit of one queued request, Koinon accepted one submission and returned `QUEUE_LIMIT_REACHED` for the other. A separate test streamed a response from an actual local Ollama model. | Queue capacity applies across the user’s conversations within a tenant. Model compatibility depends on the deployed provider and model. |
| Local Linux installer | PostgreSQL ran as UID 999 with its capabilities dropped. Keycloak connected using the generated credentials, and its realm served OpenID Connect discovery. A restart preserved database contents and the pgvector extension. An existing volume with a missing Keycloak password was repaired in place. | The [local deployment guide](local-deployment.md) covers this single-host Docker Compose profile. Production identity-provider and database deployments require their own verification. |
| Chroma on Docker for Linux AMD64 and ARM64 | On November 21, each architecture passed 21 operational checks, including restoration onto a separate volume, rollback to the original volume, and delivery of outage and low-disk alerts to a test receiver. ARM64 ran natively. AMD64 ran under QEMU. The earlier workload test completed 40 operations on each architecture. | Release qualification requires native Docker runs on both architectures from the reviewed commit, security acceptance for each exact image, and capacity, restore, and alert receipts for each GitHub-hosted reference deployment (`ubuntu-24.04` and `ubuntu-24.04-arm`) with dedicated volumes and a test alert receiver. |
| Reading an original PDF after resuming a folder | The authenticated document endpoint returned the exact retained PDF bytes after the first unchanged sync. When the Drive HTTP fixture denied access, the endpoint returned 403. Removing the source returned 503. Restoring the source allowed the read again. | Uses deployment PostgreSQL roles, versioned MinIO and a simulated Drive API. |
| Canon compatibility reads | Twenty mounted HTTP cases ran on PostgreSQL with deployment-provisioned roles, signed API credentials and browser sessions. Eight authorized user and agent reads returned native-ingested local or connected documents. Twelve denied requests stopped before native retrieval. | Compatibility routes default to disabled. An independent reviewer reproduced and approved all 20 cases. When compatibility is enabled, users and agents can read a source by ID. The policy admits these two routes among the 32 mounted Canon GET routes. It returns HTTP 503 with `LEGACY_OPERATION_UNQUALIFIED` for an otherwise authorized list, history, or streaming request. |
| Chroma generation retirement | The ARM64 product suite passed all 11 cases, including five retirement cases. After a source was deleted, its generation remained protected until the last reader finished and the retention operator released it. An upgrade with 20,001 existing journal entries preserved every entry and allowed the operator to retire an older orphaned generation. | An independent reviewer reproduced the retention and deletion cases. Both hosted native reference runs remain open. |
| Recorded documents with conversation memory | The restricted API role compared active, historical and absent memory, including releases that supplied no matching source. A changed dependency or deployment invalidated the corresponding recorded proof. The reader rejected a combined batch above 32 MiB. Both original-authority queries use UTC when hashing timestamps. An authorized read succeeded with a PostgreSQL session set to Asia/Kathmandu. Historical digests remain unavailable when their original timezone cannot be authenticated. | A signed HTTP read returned earlier text from versioned MinIO under restricted database and storage roles. Revoking and restoring the same reader's authority during retrieval suppressed that response. A change to an unrelated account in the organization preserved the authorized read. This verifies the tested Canon and S3 profile. |
| Structured compatibility glossary writes | The mounted user and agent controllers created, updated, and deleted workspace terms through both the bearer API and the browser-session API. A session write without its CSRF header returned HTTP 403. A nonmember received HTTP 403 with valid credentials, and the same-named term in a second workspace kept its original definition and provenance. The tests used distinct, deployment-provisioned PostgreSQL roles. | The six operations were exercised with a reference-free term, a term referencing one column, and a term referencing one constant metric. The browser-session test starts with a signed-in session and obtains the CSRF cookie over HTTP. Production keeps compatibility routes disabled by default. |
| Canon Java SDK | On Java 25, 65 SDK tests passed with Spring Boot 4.0.10. Separate synchronous and reactive applications consumed the installed JAR with Spring Framework 7.0.11. | Whole-product release qualification is pending. |

The local Chroma servers contained 14 Debian packages per architecture. The November 20 scans reported 58 package matches across 51 Debian advisories, including two high-severity matches. The affected ncurses utility was absent. The other high match concerns ACL handling. The cold backup runs as an unprivileged user with ACL handling disabled. Each Rust lockfile scan reported 21 matches. Nine involved target compiler inputs, three involved build-host inputs and nine appeared only in the workspace lockfile. The two critical ZIP matches were in the latter two groups. One high match involved a target TLS library. It requires certificate revocation list processing, which the reference server profile does not enable. The ingress images had zero reported matches. An independent review cleared the local candidates for native testing. Native runner qualification must check the actual hosted image digests and their scan results.

For deployment settings, see the [production guide](production.md).

## Evaluation release 26.10.0-alpha.1

That release baseline used official pyfly 26.10.18 and the native server launcher, managed dependency injection, named datasource resources and framework transactions. The clean installed-runtime baseline passed 3,912 tests, with 48 existing opt-in or infrastructure skips, and 19 deployment-utility checks with one local nginx skip. Those full suites preceded the final self-profile route correction. The rebuilt release wheel then passed the new signed native self-profile and denied-other-person regression in a separate installed environment. The complete backend source suite for that baseline passed 1,466 tests, with 39 explicit skips; its deployment checks passed 22, with one nginx skip. All five installed namespace trees matched their wheel bytes; 33,564 environment files and their modes remained unchanged through the suites, with isolated Python, no source import path and no bytecode artifacts.

| Area | Current evidence | Remaining acceptance |
| --- | --- | --- |
| Immutable RAG and history | Source and installed tests cover retained version, extraction and exact-part bindings, historical reads and current authorization. | A fresh ordinary intake-to-chat model journey on the final deployed revision. |
| Organization directory | Independent backend review passes 145 tests; tenant visibility, current permissions, revision conflicts, hierarchy cycles and source ownership have explicit regressions. | Final deployed UI and provider synchronization acceptance. |
| Typed headless SDKs | 188 canonical operations and 331 schemas. Python, TypeScript and Java suites pass 149, 43 and 1,120 tests. Installed Python/npm packages and an external Java 21 consumer pass. | Package-registry publication and configured-service acceptance of the release. |
| Retained-data PostgreSQL rehearsal | An owned database clone reached native directory revision 22 while document and structured histories remained at 20 and 17. Four new table grants and 20 read-only runtime-role probes passed. Existing data, owners, grants, roles and six object inventories were preserved; original services were untouched. | Deployment to the retained management services remains separate. |
| Migration regression | The first directory attempt exposed a 34-character revision identifier exceeding PostgreSQL's 32-character version column. A read-only comparison confirmed rollback to the exact prior clone state. The corrected 25-character identifier passed the real successor rehearsal; all three histories now have a width regression. | Further migrations require their own qualification. |
| Interface | 488 unit tests and 266 controlled browser journeys pass, including management, custom elements and a fresh installed Angular host. Initial management assets are 499,040 bytes under the unchanged 500,000-byte guard. | Fresh deployed provider and model journeys remain separate. |

The framework release is [published with verified assets](https://github.com/fireflyframework/fireflyframework-pyfly/releases/tag/v26.10.18). The earlier koinon release was [published with verified downloads](../releases/26.10.0-alpha.1.md); retained-service deployment remains separate. Product source, installed runtime, real-provider behavior, interface fixtures, retained-service deployment, external clients and package-registry publication remain distinct checks.

The following capabilities still require explicit qualification or implementation before they can be claimed as complete: curated-knowledge RLM, general durable bulk intake/query batches, complete retained-domain parity, external-provider/client acceptance and the current CIAM profile-synchronization expansion. Their configuration and integration guides must preserve those limits. The [delivery pull request](https://github.com/fireflyframework/firefly-koinon/pull/13) tracks implementation and hosted checks.

## Earlier isolated candidate, October 30, 2026

The frozen isolated runtime uses official pyfly 26.10.16. Its four installed product packages passed 3,601 tests, with 48 existing infrastructure or opt-in skips. All 543 critical cases ran without skips, including 179 secure execution cases. Source, wheel, installed files, metadata and native payloads were reconciled before and after every suite. Earlier failed installations and model attempts remain preserved. The later ingestion lifecycle changes described below have source checks; they are not included in that frozen installation or deployed to the existing management services.

| Area | Verified result | Limit |
| --- | --- | --- |
| Document RLM with a real local model | Four provider calls read the document and returned the correct source figures, sum and difference. The first final response omitted citations and was rejected; the model then supplied the actual filing reference within the same execution. | Isolated native engine check; no deployed chat, organization selector, curated knowledge or recursive-subcall acceptance. |
| RLM evidence | Immutable source version, extraction, part, content digest, tool receipts, provider requests and token ledger agree. The unchanged budget allows six root calls, no subcalls and 1,000 output tokens per request. | Correct arithmetic followed real document reads; this does not claim that the failed Python calculation itself produced the answer. |
| OAuth concurrency on PostgreSQL | Independent connections observed tenant-first blocking during application disabling and secret rotation. Audit committed, affected credentials were revoked, and unrelated credentials remained valid. | A fresh private cluster; registration-row contention was not tested separately. |
| Native migrations | An empty database and a separate synthetic version-18 database reached native revision 21 through Alembic. Historical authorization rows remained intact, with unknown registration metadata left null. Role grants and rejected mutations were checked through SQL. | Native history only; no migration of the original managed database or combined execution of all three histories. |
| Typed SDK source | Python, TypeScript and Java expose 167 operations and 306 wire definitions. Their source suites passed 142, 41 and 1,026 tests respectively. | These are contract and source checks, not live coverage of every operation or a published SDK release. |
| Upload resource cleanup | Regressions cover compressed inputs, retention of stored originals, private Parquet permissions across all seven readers, repeated cancellation, graceful shutdown, failed cleanup and ownership transfer between stages. The complete structured unit suite passed 745 tests; 24 isolated format-reader tests also passed. | Four existing optional structured tests remain skipped. Native shutdown deadlines are soft; hard-stop cleanup and Windows behavior remain unqualified. The format-reader checks exclude the parent Docker fixtures. |
| Desktop MCP package | A clean private build passed 17 tests, type checking, relocation and bounded MCPB validation. Both generated archives match their checksums. Builds reject installed dependency versions that disagree with their lock entries or lack source and integrity pins. | No actual Claude or ChatGPT installation, account linking or hosted rendering acceptance. |

Dependency checks reported no known advisories for the frontend production tree, TypeScript SDK production tree, desktop bridge production tree, 248 pinned Python dependencies and four resolved Java SDK runtime dependencies. These results describe the package versions and advisory databases checked; they do not prove the absence of vulnerabilities.

At the time of this check, the development-only MCPB tool used Zod 3, which is covered by an [upstream resource-exhaustion advisory](https://github.com/advisories/GHSA-mrhx-c7xc-m3w5). Its two audit findings describe that dependency and its parent package. The distributed bridge uses patched Zod 4.6.6 and excludes the development tool. Local validation accepts only the fixed generated regular manifest, rejects symlinks and files larger than 16 KiB, limits V8 old space to 128 MiB, and applies a 15-second timeout and 64 KiB output bound. The old-space setting is not a total process-memory limit. These controls contain validation exposure; they do not remove the upstream advisory.

Ordinary RAG now binds each versioned retrieval hit to its retained source version, extraction and exact part before model context is assembled. The document-history API and all three typed SDKs can read that exact part independently of the current search projection. Combined source checks passed 3,786 tests with 49 existing optional skips, including the deployment tests; independent reviews covered the immutable bindings and canonical authorization. A separate installed-package qualification, retained-data restoration rehearsal and normal intake-to-chat model check are still pending for this revision. Historical answers without recorded identities remain unrecorded. Curated RLM, hosted identity/client acceptance, complete capability parity and product publication also remain outstanding.

The [candidate pull request](https://github.com/fireflyframework/firefly-koinon/pull/13) records the implementation and hosted checks. The corporate-brain documentation has been published separately; that publication does not deploy the candidate application or API.

## Earlier management qualification

The following records describe earlier checkpoints. Their package versions, test counts and deployment statements apply to those checkpoints, rather than every later candidate.

The owned local environment was checked with PostgreSQL 17.11, vector 0.8.7, Redis 8.2.3 and Keycloak 26.8.1. No shared service or global PostgreSQL installation was modified.

| Observed check | Result |
| --- | --- |
| Native and both preserved knowledge migration histories | Applied through native profiles/personal-token revision and both preserved domain heads |
| Runtime PostgreSQL roles | Non-superuser, no RLS bypass; separate privileged provisioning roles |
| Document knowledge FORCE RLS | No scope hidden; foreign tenant hidden; matching scope visible; wrong-tenant insert rejected; local scope reset |
| Retained Structured knowledge service/repositories | Canonical workspace provision, conflicting tenant rejection, foreign/no-scope read denial, native outer transaction rollback |
| Real browser OIDC | Native state/PKCE/ID-token validation, canonical issuer/sub, cookie introspection |
| Session/bearer separation | Cookie-only API denied; real API access token accepted; wrong-audience ID token denied |
| Five fictional identity users | Expected tenant/role denials, editor write, last-admin protection, immediate membership revocation |
| CSRF and logout | Missing token denied; matching token logout; shared logout visible on both API instances |
| PostgreSQL sessions | Survived process restart; reused by two independent API processes |
| Redis | Authenticated ping and expiring write/read |
| Read-only operator diagnostics | Five existing native datasources, runtime/control role flags, both local storage roundtrips, tenant-bound physical HNSW index including predicate/dimension |
| Configured worker limits | Bounded parallel consumers drain on cancellation/failure; configured native job lease and explicit overrides verified |
| Concurrent PostgreSQL admission | Cap one admits one request across two threads; serialized count reads 0 then 1; provider/agent revision fences and owner-wide token cap rechecked |
| Renamed callback and integrated API | Existing identity realm/client/subjects preserved; real browser OIDC/CSRF/logout and separate signed bearer configuration verified after package rename |
| Headless Python SDK | Source and isolated installed wheel pass contract/stream tests without backend, framework or image dependencies |
| Backup and restore | Private custom archive restored into a new database; three recorded revision heads and fictional tenants inspected |

These observations do not establish live external model/connector acceptance, frontend visual acceptance, Docker image execution, production load/capacity, a published release, or a production restore. Provider readiness must be tested against each configured endpoint/model. The Compose, systemd and proxy files are deployment templates; Docker was unavailable in the local qualification environment.

## Chat and source provenance

An earlier source follow-up pinned official pyfly 26.10.14, revision `f777dceb061919722540df8db9787705ac8cb5b6`. Its eight release assets were downloaded and matched their published digests and sizes; all seven checksum entries verified. That release corrected Ollama's output-token setting while preserving explicit provider-profile overrides. The secure execution follow-up below advances the source requirement to 26.10.15. Framework publication and a product source pin do not establish runtime adoption. The earlier management deployment recorded below used pyfly 26.10.13.

One owned private-text conversation was exercised with PostgreSQL and a local model. The browser observed incremental SSE, the persisted answer and the selected file metadata. Reopening that same answer is a read-only replay; it does not establish that every configured provider supports the same workflow.

Separate rollback-only PostgreSQL checks exercised native document hydration and actual Parquet/DuckDB query execution. They verified database identity, canonical and native dataset references, the snapshots actually read, changed current snapshots and foreign-snapshot denial. These checks used no model inference. Interface fixtures test how the audit renders recorded receipts; they do not establish live source-connector acceptance.

The additive structured lineage source has passed isolated PostgreSQL tests for immutable original artifacts, ordered transformations, snapshot bindings, scope isolation and failed-publication rollback. The canonical provenance/history controller has passed signed HTTP and native dependency-resolution tests. Constructor metadata has separate native factory regressions and independent review. The later controlled rollout below separately verifies adoption by the owned management services and read-only replay.

The source-coordinate reader and canonical API have separate tests for exact snapshot identity, selected cells, row/column pagination, native scope mismatches and token restrictions. Native parser tests cover spreadsheet offsets and multiple sheets, multiline CSV records, JSON paths and other supported structured readers. The mapping describes input positions, not the derivation of individual SQL result cells.

The coordinate-table migration passed 18 rollback-only PostgreSQL checks, including the real seven-reader ingestion path, replacement/reprocessing history and RLS. It stamps the manifest with its creation transaction and admits child mappings only in that transaction. A historical transaction stamp was simulated to verify later-append rejection; the test did not commit fixtures across two transactions. Schema, grants and fixture rows were absent after rollback. A later five-check PostgreSQL exercise used real committed transactions: native CSV intake published exact coordinates, then separate runtime and control transactions rejected additions to a sealed mapping. It used no trigger disabling, transaction-ID rewriting or model calls. The later controlled rollout below separately verifies adoption by the owned management services.

Rollback-only document migration checks have also exercised immutable originals, coherent version/extraction heads, committed knowledge-content guards, 512-character actor identities and the actual lexical-search index. Outbox publisher privileges were checked separately; an operating outbox relay was not qualified. Signed HTTP tests verify exact document version/extraction preconditions before replacement or reprocessing.

Historical origins without a recorded manifest remain unknown. Immutable raw-document integration and the curated publication/retrieval lifecycle are still being qualified. External ingestion-database connectors are not qualified. Current configuration must not fill historical origin gaps.

At that SDK checkpoint, the shared Python, TypeScript and Java contract contained 144 canonical operations and 271 schemas, with 10 separately qualified retained glossary operations. Source mapping and generated-reference checks agreed. An earlier SDK checkpoint covering 142 operations and 258 schemas passed 108 Python tests, 35 TypeScript tests and 852 Java tests; its isolated installed wheel, npm archive and external typed Java 21 consumer also passed. Those historical results do not establish a fresh installed-client qualification of later changes or complete replacement of every original domain capability.

The canonical file-append endpoint retains an existing dataset identity and appends all materialized sections as new tables, with a bound of 128 sections. Append mode refuses existing table-name collisions without changing the previous native table, and any materialization failure prevents successful publication. Private intake claims and completed idempotency receipts survive catalog edits and cannot be physically deleted through the catalog API. Exact request replays recheck permissions without repeating native work; changed payloads or file-version inputs are rejected. Pending or failed intake blocks canonical query/schema and affected retained reads. Native sections still commit independently: prior snapshots and files remain preserved, while explicit reconciliation recovery, full native/provider append acceptance and async/bulk intake remain unqualified.

Eleven additional PostgreSQL checks exercised append claims and publication using real primary database transactions and a controlled native port. Separate connections observed row-lock waits, competing claims, durable replay, cancellation, membership/token revocation and rollback of a partially projected result. An independent reviewer reran all eleven checks. This proves canonical transaction behavior; it does not qualify the complete native ingestion pipeline.

The coordinate, exact document-part/revision and current curated contracts are included in that installed-client gate. Managed backend rollout remains a separate acceptance step. Interface fixtures test presentation independently. The standalone structured unit suite passed 592 tests. Its full suite also attempted 126 Docker-dependent integration tests, which failed during environment setup because Docker was unavailable. The isolated PostgreSQL checks above are distinct from that original container-based suite.

Twelve opt-in PostgreSQL regressions passed in a dedicated owned database clone using existing non-superuser roles without RLS bypass. They exercised exact consent, actual native commit, controlled acknowledgement loss, receipt-only reconciliation, primary acknowledgement and retrieval through the lexical corpus. The conversation input was a controlled snapshot over real immutable source parts; no model was called. A second integration reviewer reran all twelve tests and checked their source hashes.

The same checks exercised authorized document parts across workspaces, rejected missing or denied source admission, restored scope after nested reads, exceptions and cancellation, and retained source locks until the destination transaction committed. Direct destination-scoped reads could not see source-workspace rows; foreign-workspace writes were rejected. Revoked originating tokens and changed final source revisions prevented publication. The private fixture database received its own migrations and object grants; managed databases and API processes were unchanged.

These results cover immutable document-part evidence, not every historical citation representation or a live HTTP/browser conversation. The current curated implementation still blocks sharing/export and further derivation from published knowledge until transitive source permissions are qualified.

## Earlier publication checkpoint

The October 28 publication candidate passed 886 backend tests with 31 explicit infrastructure skips. The default run excludes opt-in PostgreSQL tests; a separate dedicated database run passed 14 checks for durable application authorization, concurrent reconnect/revoke and transaction rollback. That concurrency check exposed a lock-order deadlock, which was fixed and rechecked with independent connections. Retained databases and application processes were unchanged. Unfinished bulk-intake foundations are excluded from this candidate.

The current frontend passed 259 library and 31 management unit tests, 175 Chromium tests, configured lint/type checks, all builds and a fresh packed Angular consumer. Account management uses full pages with direct standalone links, browser back/forward support and a validated one-time return destination across sign-in. Embedded components do not read or change their host URL. Screenshots use controlled API fixtures. Management's initial bundle is 495,282 bytes against the unchanged 500,000-byte guard; Elements is 451,176 bytes and the catalog is 456,554 bytes. Chat defers the OpenUI renderer until an artifact appears. These measurements cover the built entry points, not production network performance.

The management proxy template has a dedicated native nginx CI gate for deep links, asset media types, backend routing and incremental SSE. Local qualification skipped that test because nginx was unavailable; template publication and a successful hosted gate are separate checks.

A private backup restored into a new database with all 99 recorded table counts and the three original migration heads intact. The clone alone advanced to primary revision 0014, document revision 0020 and structured revision 0017. Seven rehearsal checks covered RLS, immutable guards and exact runtime object capabilities. An isolated current API then passed 14 authenticated SDK read checks with model calls disabled. That rehearsal did not modify the existing services. Their scheduled session and expired private-file cleanup remained active; the retained conversation and its evidence were checked separately. The subsequent managed rollout is recorded below; neither exercise establishes production acceptance or ownership recovery.

The Library metadata projection passed signed HTTP, current-permission and typed-client regressions plus an independent PostgreSQL rollback exercise. Visible child counts use the same access boundary as the list. Numeric metadata rejects booleans, negative or unsafe values; unknown values remain null. Tags admit recorded strings only and preserve custom display case. The catalog uses four fixed SQL statements per nonempty page and one batched author-profile lookup, independently of page size; authentication and permission checks remain separate. This query-count check does not establish production capacity.

## Managed rollout and organization navigation follow-up

The two owned local management API instances were subsequently updated to the merged application source and official pyfly 26.10.13. Before migration, the primary instance was drained, its database was archived privately and restored into a new database with all 99 recorded table counts and three migration heads preserved. The exact migration source was rehearsed against that restore before the managed database advanced to native revision 0016, document revision 0020 and structured revision 0017. Existing roles, memberships and object capabilities were preserved; only the rehearsed capabilities on newly introduced objects were added. Original object stores and operator configuration were retained.

Actual browser OIDC login, Library, profile and application pages were exercised against these services without intercepted responses. Retained conversation message identities, text and run references matched across both API instances. A foreign workspace read was denied. The saved answer opened with its Sources and Execution audit, including the recorded private-file digest. That file had expired, so the interface correctly distinguishes a retained receipt from available original bytes. This is saved-answer replay; it is not new model inference or live external-client acceptance.

The organization-navigation frontend follow-up passed 276 library units, 43 management units and 190 Chromium tests using controlled API fixtures, plus lint, type checks, all entry-point builds and an independent packed Angular consumer. It fixes a delayed organization load overwriting a later navigation, restores only currently authorized organization choices for the same signed-in subject, and removes technical agent selection from the ordinary composer. Embedded components retain host-controlled navigation. Management's initial bundle is 497,001 bytes against the unchanged 500,000-byte guard. Independent review found no actionable source issues; deploying compiled assets and checking the live browser remain separate acceptance steps. Persistent organization chat configuration is a subsequent backend capability and is not established by hiding the selector.

## Organization chat and cloud storage source follow-up

The organization default is a separate persisted setting with scoped reads, organization-level `agents:write`, atomic revision checks and actor/time audit. Standard chat uses exactly that saved runnable default; clearing, disabling or losing access does not choose another agent. Explicit SDK calls and Settings trials retain their chosen agent identity. Native revision `koinon_0017_org_chat` follows revision 0016 and preserves the existing agents and run references. See the [organization default qualification](organization-chat-qualification.md) for source and installed SDK checks, four additional PostgreSQL migration/FK/concurrency tests on a dedicated restore, and the separate runtime-role acceptance boundary.

Azure Blob Storage and Google Cloud Storage are integrated across original documents, structured objects and private attachments through an independent storage package. The isolated publication candidate passed 901 backend tests with 31 explicit infrastructure skips, configured Ruff/Pyright and all 51 storage tests in its backend environment. A fresh isolated installation of all four publication-candidate wheels separately passed 107 tests without source imports, including actual Azure/GCS SDK HTTP operations, real Parquet, governed native DuckDB execution and the snapshot-provenance regression. Candidate, wheel and installed copies matched 777 Python files, 16 resources and six legal files; 807 source/configuration inputs remained unchanged. Independent storage review found no actionable issues and passed 71 controlled tests. These are controlled HTTP services, not live cloud accounts. The [storage guide](storage.md) records immutable-key behavior, 64 MiB object/aggregate query scratch bounds, private temporary-file cleanup and credential/IAM acceptance limits.

A new actual local-model conversation subsequently completed through the managed API and independent worker: a private text upload, original-byte SHA-256/download verification, extraction, `search_private_attachments`, incremental SSE and a persisted answer with a complete recorded private-source receipt. The browser reopened that answer and its digest at desktop and mobile sizes without API interception. No organizational knowledge was added or updated. An official MCP client also initialized against the managed endpoint, discovered all eight fixed tools and read actual scoped context, catalog, schema and the new answer audit. This qualifies those local operations; it does not establish an external Claude/ChatGPT client connection or live cloud-provider acceptance.

The follow-up query check also found that versioned schema retrieval omitted a recorded snapshot identifier from its SQL projection. A regression failed before the projection fix and passed afterward; missing evidence still blocks generation. Existing direct-SQL policy was left unchanged. A successful fresh natural-language dataset query after deployment remains a separate acceptance step.

The organization-default frontend source and compact-action follow-up passed 290 library and 43 management unit tests and 198 controlled Chromium cases, all builds, lint/type checks, packed-consumer and bundle gates. The unchanged 500,000-byte guard admits its 499,223-byte management entry point. The compatible build-tool patch also leaves npm audit with zero reported vulnerabilities. Answer actions use 32-pixel desktop controls and 44-pixel mobile targets; keyboard focus remains inside the scrollport. The subsequent owned deployment applied revision 0017 and this frontend after the separate backup and migration rehearsal below.

## Managed organization default and action-layout acceptance

The owned deployment subsequently advanced to native revision 0017 while preserving document revision 0020 and structured revision 0017. A fresh quiesced exported-snapshot backup restored into another database with its complete row counts intact. The rehearsal was bound to the exact source, complete migration inventory, dump, capability baseline and stopped-process window; the same checks preceded managed DDL. Existing agent/run/job fingerprints, datasource role capabilities, role flags and memberships were preserved. Only SELECT/INSERT/UPDATE on the new organization-setting table was added to the existing primary role. The other four datasource roles have no rights to that table. Future private-file expiry jobs remained scheduled and unchanged.

Both API instances and the independent conversation worker now run four separately qualified installed wheels without source imports. Through the actual administrator interface, the organization default was saved once at revision one. A new standard chat used that exact agent, accepted a private text file, returned local-model SSE and retained a complete private-source receipt. Desktop/mobile replay checked all three action targets at 32/44 pixels, aligned controls and a fully contained keyboard focus ring. Both API instances returned the same saved message identities/text, and the original download matched the uploaded SHA-256. These browser checks used no response interception. All 66 document/structured domain tables also matched the fresh restore by complete row fingerprints after these operations.

Independent installed Python, TypeScript and Java SDK consumers each completed three actual GET operations: organization settings, dataset schema and that answer's source audit. All nine requests returned HTTP 200. This is three live reads per SDK, not live coverage of all 142 operations. The two temporary verification tokens were revoked; a subsequent bearer request returned HTTP 401. The post-merge Product, SDK and Pages workflows succeeded, and the published Azure/GCS guide, Foundation footer and local Manrope assets were read back from Pages.

## Query consent and deferred Settings follow-up

Source regressions identified two additional cases. A late provider-metadata response could overwrite a selected Settings section, or clear an earlier Agents failure. The initialization now starts metadata without delaying section selection and never navigates afterward. The editable frontend passed 296 library units, 43 management units and 204 controlled Chromium cases, plus its existing build/type/lint/packed-consumer gates; the unchanged initial budget remains 499,223 of 500,000 bytes.

Successful canonical queries must not publish reusable examples as a side effect. Their borrowed native authority remains read/execute only, even for an administrator. Optional native draft learning now requires an enabled policy and explicit author authority; drafts remain outside retrieval and indexing until approval. Approval computes a compatible vector before changing state and publishes it in the same transaction. A private PostgreSQL row-version snapshot, source and review-state checks prevent a later committed rejection from being overwritten, including repeated rejection of an already rejected example. Public DTOs and database schema remain unchanged; explicit reapproval remains available.

Four tests on a fresh private Unix-socket PostgreSQL 17.11 fixture verified row-version concurrency, both starting states, fresh reapproval and private-field isolation. That fixture did not include pgvector. Native transaction/vector publication and full retrieval joins were separately exercised through a controlled SQLite SQL protocol adapter, including source/active-space fences, failed-write rollback and rejection retaining historical vectors. These observations do not establish live external-provider behavior or PostgreSQL pgvector approval acceptance. No existing examples or vectors were deleted, approved or backfilled by the qualification.

The subsequent navbar polish exposes the existing section icons and retains the native organization selector with a labeled, bordered 44-pixel control. Two focused controlled browser cases verified desktop/mobile composition, long organization names, selection and keyboard navigation. Library/application units, lint, types and production builds passed. Its management entry point is 499,940 bytes under the same 500,000-byte guard; no icon or menu dependency was added. These source checks are separate from deployment and actual browser acceptance.

## Organization knowledge behavior candidate

Organization administrators can configure document RAG/RLM and bounded retrieval, analysis and structured-query parameters through Settings and the typed API. A policy revision is captured with each new chat run; queue execution, retries, direct search/query and answer audits use that recorded identity. Workspace permissions do not grant organization configuration rights. Historical answers without a policy receipt remain unknown.

An isolated installation of all four candidate wheels passed 679 application tests, 30 document runtime/reader tests and one structured pipeline test without source imports. Four additional PostgreSQL 17.11 cases exercised the real additive native18 migration, retained history and foreign keys, independent-connection create/update races, audit rollback and tenant isolation in a fresh private Unix-socket cluster. The predecessor schema was source-derived; this is not a restored managed-database rehearsal. Installed artifacts matched 786 Python files, 16 resources and six legal files, with 816 runtime/configuration inputs unchanged during qualification.

The combined RLM regression passes the admitted policy through the native adapter, CQRS handler, subprocess analysis engine and immutable document reader, then verifies exact citations and source-part identities. Its model is controlled and makes no network request. Separate regressions cover concurrent request policies, preserved model-factory/datasource bindings, token-ledger isolation and multiple-workspace receipt boundaries. RLM requires recorded immutable document views and remains unqualified for curated knowledge; neither limitation triggers an automatic fallback or source reprocessing.

Those subprocess regressions do not qualify code isolation. A subsequent test using an owned synthetic file and loopback listener demonstrated that restricted CPython execution could access host capabilities. That finding led to the isolated persistent execution candidate below. At that checkpoint, real local-model trials had not produced an accepted RLM answer; valid action syntax and respected token limits alone did not establish successful source use or a correct answer. The operating organization remains in RAG.

That SDK checkpoint exposed 144 canonical operations and 271 schemas. The new policy methods, bounds and applied snapshots passed source and installed consumer checks: 122 Python tests, 37 TypeScript tests and 878 Java tests on each of JDK 21 and 25. These tests did not establish live coverage of every operation. Managed migration, deployment, actual administrator saves and live-provider RLM acceptance were separate steps.

The final Settings build passed 317 library units, 43 management units and the complete 214-case controlled browser suite, plus configured lint/type checks, all entry-point builds, a packed Angular consumer and locale checks. Browser geometry and read-count assertions wait for the final visible view without relaxing their limits. Both locale registration orders preserve all 1,294 canonical Spanish translations; five affected Spanish browser cases passed after the label correction. Its initial management bundle is 499,801 bytes under the unchanged 500,000-byte guard. Source screenshots use controlled responses; they are not captures of a deployed organization policy.

## Secure iterative execution candidate

The follow-up requires pyfly 26.10.15 at official revision `bd613b9d17788354864b43f87d92d05ea48a12fb`. Its published wheel is byte-identical to the independently reviewed candidate; anonymous downloads, release checksums and all 1,146 framework namespace files were reconciled with source and the source archive. Hosted installed-wheel tests exercised the native runtime on Linux separately from local Darwin checks.

The first four-package installation passed 3,226 tests without source imports, plus 117 focused execution and protocol cases without skips. Its installation preceded publication, and its exact archive bytes were subsequently verified against the public release; no installation-origin metadata was rewritten.

A fresh installation using the official download also rejects blank finals through trusted validation feedback within the existing turn limit. It passed 3,255 tests and another 146 focused execution and protocol cases without critical skips. The full-suite result includes 48 infrastructure or opt-in skips, including five PostgreSQL container cases where Docker was unavailable; it does not establish those cases or production capacity. Source, wheels, installed metadata, legal files and native runtime payloads matched before and after testing.

The required engine now rejects legacy execution, unexecuted plaintext and unrestricted forced-final fallback. Independent review also exercised authority changes, callback deadlines, source-read preconditions, terminal cleanup and both action protocols. A real local-model run reached the isolated document reader and a traced final response, but failed the semantic answer check. Real-model and HTTP/browser RLM acceptance remain pending; the operating organization remains in RAG.

## Product acceptance still required

The original capability review still contains partial and missing product workflows, including dataset-append recovery/async/bulk intake, the remaining curated lifecycle transitions and semantic authoring. Complete migration parity, external identity-provider acceptance, production capacity and a production release remain separate acceptance steps. The original projects must remain available until the replacement has passed those steps.

Copyright 2026 Firefly Software Foundation. Licensed under Apache-2.0. Made with <3.
