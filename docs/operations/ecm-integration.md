<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->
# Connect an external ECM

For a Google Drive or SharePoint folder, start with [Synchronize a Google Drive or SharePoint folder](../guides/user-journeys.md#synchronize-a-google-drive-or-sharepoint-folder). For another enterprise content management (ECM) system or a caller-managed import, use the custom integration guidance below.

## Choose an integration

| Product surface | What it supplies |
| --- | --- |
| Connected content sources | Delegated Google Drive, OneDrive, and SharePoint adapters. The folder API accepts a provider folder and a writable Koinon Library folder for preview. The application offers **New synchronization** when the installation reports that folder execution is available. Reading imported content requires current Koinon and source access. |
| Canonical file upload and document/dataset content APIs | Authorized byte ingestion, source identities, historical versions/snapshots and guarded replacement for custom imports. |
| Local, S3, Azure Blob and GCS stores | Deployment-owned persistence for the storage roles that support each backend. The Library destination picker selects a folder in Koinon. |
| Entra/Google Workspace corporate adapters | Identity, group and supported personal-profile synchronization. |
| Connected MCP applications and external review APIs | Explicit external read receipts and bounded reviewed text/file handoff, under the existing client and consent boundary. |

Content sources and synchronization are opt-in. The worker retains synchronized originals in separately configured storage. Local PostgreSQL and MinIO tests exercise retention and recovery. Local HTTP simulators exercise two-page folder listings, downloads, and incremental changes for Google Drive, OneDrive, and SharePoint. The Google Drive worker test publishes a PDF and a workbook and checks their bytes against the recorded MinIO versions. The public API checks worker readiness before applying the folder policy. An update to an existing paused folder requires a separate resume action.

For a synchronization created with **New synchronization**, the worker establishes a starting inventory on its first run. Google Drive saves a change token before listing the selected folder, then reads changes made during the listing. OneDrive and SharePoint use Microsoft Graph’s drive-level delta feed for the initial inventory. The worker applies the selected root, subfolder setting, and exclusions before importing files.

Later scheduled checks and **Sync now** use the saved position in the provider’s change feed. A worker restart can resume from the saved progress. Provider traffic depends on changes in the feed, including changes outside the selected folder that the worker must check. A folder move can also require listing its children. If the provider reports that the saved position has expired, the worker rebuilds the inventory and reconciles it with the mapping. Budget for a larger check during recovery. Older single-mode mappings continue to list their selection until you [change how the folder processes files](../guides/user-journeys.md#change-how-an-existing-folder-processes-files).

A live Google Drive adapter check listed a folder and its subfolder, verified four downloads, and observed a workbook edit in the Drive change feed. A deployed worker also picked up an edited workbook on its next scheduled check. Separate SharePoint and OneDrive simulator tests verified that scheduled edits updated the existing table and preserved both original files. Qualify SharePoint sign-in, site discovery, reading, and updates against the intended Microsoft tenant before relying on them there. See [retained-original storage and local tests](storage-configuration.md#test-synchronized-originals-with-local-minio).

## Verify an existing paused folder

Use the v2 content-source API for the tenant that owns the mapping. After validating the selected provider folder, send the selection, validation ID, expected mapping revision and client operation ID to `POST mappings/{mapping_id}/upgrade-operations`. The API returns HTTP 202 with an operation ID. Keep that ID to retrieve progress after reopening the application.

The following paths are relative to `mappings/{mapping_id}/upgrade-operations/{operation_id}`.

| Request | Result |
| --- | --- |
| `GET` | Read the state, totals, verified and failed counts, and expiration time. The total is final when `sealed` is true. |
| `GET /items` | List file verification states. Request 1 to 100 rows with `limit` and pass the returned `next_cursor` as `cursor` for the next page. A file ID is visible only while the caller can read it. |
| `POST /cancel` | Stop this verification and keep the folder paused. |
| `POST /renew` | Submit the validated selection again to renew verification for the same operation. |
| `POST /review` | Once ready, submit the validated selection and obtain the policy review receipt. |
| `POST /apply` | Apply that reviewed policy using the receipt and the expected revision. The folder stays paused until the operator resumes it. |

The verifier inspects up to 1,024 tracked objects per paused-folder configuration change, or the configured scan limit when lower. A larger population returns `needs_review` with issue `population_limit` and leaves the existing configuration in place.

## Integrate a custom ECM through supported boundaries

An external integration owns ECM authentication, retrieval and its source-side permission decision. It then uses the [Python](../guides/python-knowledge.md), [TypeScript](../guides/typescript-knowledge.md) or [Java](../guides/java-knowledge.md) SDK with a narrowly scoped koinon identity and an explicitly authorized destination. For a file handoff, use the actual upload/content APIs and retain their receipts before processing another item.

Keep an integration ledger containing the real ECM system/object/version identifiers, retrieval time, original-byte digest, permission decision, selected destination and returned koinon source/asset/version identities. Preserve externally reported metadata as such. A display URL, catalog metadata value or caller-supplied “version” does not create a trusted immutable `SourceReference`. Do not modify blob keys or manufacture history rows to simulate imported provenance.

For supported MCP handoff, use genuine server-issued read receipt IDs and the typed external text/file review flow. Origin remains explicitly external/unverified where recorded. The embedded person-review component supplies the actual approval authority; public SDK callers cannot fetch a component-only approval nonce or automatically consent on the user's behalf. See [MCP knowledge management](../guides/mcp-knowledge-management.md).

For custom uploads, the integration owns the relationship between external permissions and koinon access. Choose a destination whose actual memberships and publication policy admit the content, and explicitly manage later access changes through existing authorized operations. A service account's ECM read permission is not permission to publish the file to every member of a shared workspace. Position/department metadata is not an access grant.

Remote edits/deletions and permission revocations need an explicitly governed integration policy. Reconcile the real external version with the current returned koinon revision/digest before replacement; never bypass `If-Match`, infer an overwrite or replay an unknown upload outcome. Capture enough information to explain a stale or removed source without claiming live synchronization. A custom upload does not automatically revoke koinon grants when an ECM access control list changes.

## Keep bulk and recovery boundaries explicit

The direct canonical upload accepts one file per request, with a configured maximum of 32 MiB. A caller-owned loop around that endpoint is not a durable atomic bulk import. Persist each accepted receipt and stop on ambiguous outcomes; a plain source upload does not acquire idempotency merely because the integration has an external object ID.

For queued files and restart reconciliation, use the canonical [durable file-batch workflow](../guides/bulk-intake.md). It admits exact manifests and raw originals up to 128 MiB per file and 512 MiB per batch, subject to effective lower bounds and retained quotas. The installation must configure [independent staging and consumers](durable-bulk.md). Preserve the batch, item, original-byte and source-version receipts in the ECM integration ledger. Explicitly keyed admission, upload and submission do not make all files a single atomic import.

The retained structured package's inline bulk handlers and multipart transport are different from that governed batch API. ECM chunk transfer, cloud multipart sessions and server knowledge ingestion are also different layers. None supplies an automatic ECM permission mirror or remote-change crawler. Qualify throughput, partial failures, cancellation and replay policy separately using owned test data and real deployment identities before claiming production synchronization or large-scale ingestion.

Copyright 2026 Firefly Software Foundation. Licensed under Apache-2.0. Made with <3.
