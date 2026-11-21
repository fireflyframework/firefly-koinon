<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Sources, files and lineage

[All API areas](index.md)

Use the linked wire models for field constraints. Operation metadata does not enumerate every possible HTTP error or replace current server authorization.

## On this page

- [Get (SourceCapabilitiesController)](#sourcecapabilitiescontroller-get) (GET)
- [List (ContentConnectionsController)](#contentconnectionscontroller-list) (GET)
- [Get (ContentConnectionsController)](#contentconnectionscontroller-get) (GET)
- [Disconnect (ContentConnectionsController)](#contentconnectionscontroller-disconnect) (POST)
- [Sites (ContentConnectionsController)](#contentconnectionscontroller-sites) (GET)
- [Drives (ContentConnectionsController)](#contentconnectionscontroller-drives) (GET)
- [Children (ContentConnectionsController)](#contentconnectionscontroller-children) (GET)
- [Start (FolderUpgradeController)](#folderupgradecontroller-start) (POST)
- [Status (FolderUpgradeController)](#folderupgradecontroller-status) (GET)
- [Items (FolderUpgradeController)](#folderupgradecontroller-items) (GET)
- [Cancel (FolderUpgradeController)](#folderupgradecontroller-cancel) (POST)
- [Renew (FolderUpgradeController)](#folderupgradecontroller-renew) (POST)
- [Review (FolderUpgradeController)](#folderupgradecontroller-review) (POST)
- [Apply (FolderUpgradeController)](#folderupgradecontroller-apply) (POST)
- [Review excluded items (SourceMappingController)](#sourcemappingcontroller-review-excluded-items) (GET)
- [Excluded items (SourceMappingController)](#sourcemappingcontroller-excluded-items) (GET)
- [Replacement preview (SourceMappingController)](#sourcemappingcontroller-replacement-preview) (POST)
- [Mappings page (SourceMappingController)](#sourcemappingcontroller-mappings-page) (GET)
- [Get (SourceMappingController)](#sourcemappingcontroller-get) (GET)
- [Runs (SourceMappingController)](#sourcemappingcontroller-runs) (GET)
- [Initial operation (SourceMappingController)](#sourcemappingcontroller-initial-operation) (GET)
- [Operation (SourceMappingController)](#sourcemappingcontroller-operation) (GET)
- [Run (SourceMappingController)](#sourcemappingcontroller-run) (GET)
- [Run items (SourceMappingController)](#sourcemappingcontroller-run-items) (GET)
- [Cancel (SourceMappingController)](#sourcemappingcontroller-cancel) (POST)
- [Retry (SourceMappingController)](#sourcemappingcontroller-retry) (POST)
- [Review (SourceMappingController)](#sourcemappingcontroller-review) (POST)
- [Items (SourceMappingController)](#sourcemappingcontroller-items) (GET)
- [Create (SourceMappingController)](#sourcemappingcontroller-create) (POST)
- [Revise (SourceMappingController)](#sourcemappingcontroller-revise) (POST)
- [Apply (SourceMappingController)](#sourcemappingcontroller-apply) (POST)
- [Sync (SourceMappingController)](#sourcemappingcontroller-sync) (POST)
- [Pause (SourceMappingController)](#sourcemappingcontroller-pause) (POST)
- [Resume (SourceMappingController)](#sourcemappingcontroller-resume) (POST)
- [Retire (SourceMappingController)](#sourcemappingcontroller-retire) (POST)
- [Review excluded items (FolderMappingController)](#foldermappingcontroller-review-excluded-items) (GET)
- [Excluded items (FolderMappingController)](#foldermappingcontroller-excluded-items) (GET)
- [Replacement preview (FolderMappingController)](#foldermappingcontroller-replacement-preview) (POST)
- [Mappings page (FolderMappingController)](#foldermappingcontroller-mappings-page) (GET)
- [Get (FolderMappingController)](#foldermappingcontroller-get) (GET)
- [Runs (FolderMappingController)](#foldermappingcontroller-runs) (GET)
- [Initial operation (FolderMappingController)](#foldermappingcontroller-initial-operation) (GET)
- [Operation (FolderMappingController)](#foldermappingcontroller-operation) (GET)
- [Run (FolderMappingController)](#foldermappingcontroller-run) (GET)
- [Run items (FolderMappingController)](#foldermappingcontroller-run-items) (GET)
- [Cancel (FolderMappingController)](#foldermappingcontroller-cancel) (POST)
- [Retry (FolderMappingController)](#foldermappingcontroller-retry) (POST)
- [Review (FolderMappingController)](#foldermappingcontroller-review) (POST)
- [Items (FolderMappingController)](#foldermappingcontroller-items) (GET)
- [Create (FolderMappingController)](#foldermappingcontroller-create) (POST)
- [Revise (FolderMappingController)](#foldermappingcontroller-revise) (POST)
- [Apply (FolderMappingController)](#foldermappingcontroller-apply) (POST)
- [Sync (FolderMappingController)](#foldermappingcontroller-sync) (POST)
- [Pause (FolderMappingController)](#foldermappingcontroller-pause) (POST)
- [Resume (FolderMappingController)](#foldermappingcontroller-resume) (POST)
- [Retire (FolderMappingController)](#foldermappingcontroller-retire) (POST)
- [Owned (FolderMappingValidationController)](#foldermappingvalidationcontroller-owned) (GET)
- [Discard (FolderMappingValidationController)](#foldermappingvalidationcontroller-discard) (POST)
- [Begin (FolderMappingValidationController)](#foldermappingvalidationcontroller-begin) (POST)
- [Receipt (FolderMappingValidationController)](#foldermappingvalidationcontroller-receipt) (GET)
- [Status (FolderMappingValidationController)](#foldermappingvalidationcontroller-status) (GET)
- [Advance (FolderMappingValidationController)](#foldermappingvalidationcontroller-advance) (POST)
- [Items (FolderMappingValidationController)](#foldermappingvalidationcontroller-items) (GET)
- [Abandon (FolderMappingValidationController)](#foldermappingvalidationcontroller-abandon) (POST)
- [Get (FolderCapabilitiesController)](#foldercapabilitiescontroller-get) (GET)
- [Owned (SourceMappingValidationController)](#sourcemappingvalidationcontroller-owned) (GET)
- [Discard (SourceMappingValidationController)](#sourcemappingvalidationcontroller-discard) (POST)
- [Begin (SourceMappingValidationController)](#sourcemappingvalidationcontroller-begin) (POST)
- [Receipt (SourceMappingValidationController)](#sourcemappingvalidationcontroller-receipt) (GET)
- [Status (SourceMappingValidationController)](#sourcemappingvalidationcontroller-status) (GET)
- [Advance (SourceMappingValidationController)](#sourcemappingvalidationcontroller-advance) (POST)
- [Items (SourceMappingValidationController)](#sourcemappingvalidationcontroller-items) (GET)
- [Abandon (SourceMappingValidationController)](#sourcemappingvalidationcontroller-abandon) (POST)
- [Get (SourceReaderSelectionController)](#sourcereaderselectioncontroller-get) (GET)
- [Replace (SourceReaderSelectionController)](#sourcereaderselectioncontroller-replace) (PUT)
- [Capabilities (FileBatchController)](#filebatchcontroller-capabilities) (GET)
- [Create (FileBatchController)](#filebatchcontroller-create) (POST)
- [List (FileBatchController)](#filebatchcontroller-list) (GET)
- [Get (FileBatchController)](#filebatchcontroller-get) (GET)
- [Items (FileBatchController)](#filebatchcontroller-items) (GET)
- [Content (FileBatchController)](#filebatchcontroller-content) (PUT)
- [Receipt (FileBatchController)](#filebatchcontroller-receipt) (GET)
- [Submit (FileBatchController)](#filebatchcontroller-submit) (POST)
- [Cancel (FileBatchController)](#filebatchcontroller-cancel) (POST)
- [Reconcile (FileBatchController)](#filebatchcontroller-reconcile) (POST)
- [Recover original (FileBatchController)](#filebatchcontroller-recover-original) (POST)
- [Processing recovery (FileBatchController)](#filebatchcontroller-processing-recovery) (GET)
- [Recover processing (FileBatchController)](#filebatchcontroller-recover-processing) (POST)
- [Upload (KnowledgeController)](#knowledgecontroller-upload) (POST)
- [Schema (KnowledgeController)](#knowledgecontroller-schema) (GET)
- [Lineage (KnowledgeController)](#knowledgecontroller-lineage) (GET)
- [Document chunks (KnowledgeController)](#knowledgecontroller-document-chunks) (GET)
- [Document original (KnowledgeController)](#knowledgecontroller-document-original) (GET)
- [Reingest document (ContentController)](#contentcontroller-reingest-document) (POST)
- [Reingest table (ContentController)](#contentcontroller-reingest-table) (POST)
- [Document (ContentController)](#contentcontroller-document) (POST)
- [Table (ContentController)](#contentcontroller-table) (POST)
- [Append (DatasetFilesController)](#datasetfilescontroller-append) (POST)
- [Versions (DocumentHistoryController)](#documenthistorycontroller-versions) (GET)
- [Version (DocumentHistoryController)](#documenthistorycontroller-version) (GET)
- [Extractions (DocumentHistoryController)](#documenthistorycontroller-extractions) (GET)
- [Parts (DocumentHistoryController)](#documenthistorycontroller-parts) (GET)
- [Part (DocumentHistoryController)](#documenthistorycontroller-part) (GET)
- [Original (DocumentHistoryController)](#documenthistorycontroller-original) (GET)
- [Versions read (DocumentHistoryReadController)](#documenthistoryreadcontroller-versions-read) (POST)
- [Version read (DocumentHistoryReadController)](#documenthistoryreadcontroller-version-read) (POST)
- [Extractions read (DocumentHistoryReadController)](#documenthistoryreadcontroller-extractions-read) (POST)
- [Parts read (DocumentHistoryReadController)](#documenthistoryreadcontroller-parts-read) (POST)
- [Part read (DocumentHistoryReadController)](#documenthistoryreadcontroller-part-read) (POST)
- [Original read (DocumentHistoryReadController)](#documenthistoryreadcontroller-original-read) (POST)
- [Snapshot (TableProvenanceController)](#tableprovenancecontroller-snapshot) (GET)
- [History (TableProvenanceController)](#tableprovenancecontroller-history) (GET)
- [Manifest (TableCoordinateController)](#tablecoordinatecontroller-manifest) (GET)
- [Cells (TableCoordinateController)](#tablecoordinatecontroller-cells) (POST)
- [Rows (TableCoordinateController)](#tablecoordinatecontroller-rows) (GET)
- [Columns (TableCoordinateController)](#tablecoordinatecontroller-columns) (GET)
- [Snapshot read (TableProvenanceReadController)](#tableprovenancereadcontroller-snapshot-read) (POST)
- [History read (TableProvenanceReadController)](#tableprovenancereadcontroller-history-read) (POST)
- [Manifest read (TableProvenanceReadController)](#tableprovenancereadcontroller-manifest-read) (POST)
- [Rows read (TableProvenanceReadController)](#tableprovenancereadcontroller-rows-read) (POST)
- [Columns read (TableProvenanceReadController)](#tableprovenancereadcontroller-columns-read) (POST)
- [Schema read (KnowledgeReadController)](#knowledgereadcontroller-schema-read) (POST)
- [Lineage read (KnowledgeReadController)](#knowledgereadcontroller-lineage-read) (POST)
- [Document chunks read (KnowledgeReadController)](#knowledgereadcontroller-document-chunks-read) (POST)
- [Document original read (KnowledgeReadController)](#knowledgereadcontroller-document-original-read) (POST)

<!-- operation: SourceCapabilitiesController.get -->
<a id="sourcecapabilitiescontroller-get"></a>

## Get (SourceCapabilitiesController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/capabilities
```

Contract operation: `SourceCapabilitiesController.get`.

| SDK | Method |
| --- | --- |
| Python | `source_capabilities` |
| TypeScript | `contentSources.capabilities` |
| Java | `client.contentSources.capabilities` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceCapabilitiesOutput`](../models/sourcecapabilitiesoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: ContentConnectionsController.list -->
<a id="contentconnectionscontroller-list"></a>

## List (ContentConnectionsController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/connections
```

Contract operation: `ContentConnectionsController.list`.

| SDK | Method |
| --- | --- |
| Python | `source_connections` |
| TypeScript | `contentSources.list` |
| Java | `client.contentSources.list` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `limit` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceConnectionPage`](../models/sourceconnectionpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: ContentConnectionsController.get -->
<a id="contentconnectionscontroller-get"></a>

## Get (ContentConnectionsController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/connections/{connection_id}
```

Contract operation: `ContentConnectionsController.get`.

| SDK | Method |
| --- | --- |
| Python | `source_connection` |
| TypeScript | `contentSources.get` |
| Java | `client.contentSources.get` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `connection_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceConnectionOutput`](../models/sourceconnectionoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: ContentConnectionsController.disconnect -->
<a id="contentconnectionscontroller-disconnect"></a>

## Disconnect (ContentConnectionsController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/connections/{connection_id}/disconnect
```

Contract operation: `ContentConnectionsController.disconnect`.

| SDK | Method |
| --- | --- |
| Python | `disconnect_source_connection` |
| TypeScript | `contentSources.disconnect` |
| Java | `client.contentSources.disconnect` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `connection_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceConnectionRevision]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceConnectionRevision`](../models/sourceconnectionrevision.md) |
| Response schema | [`SourceConnectionOutput`](../models/sourceconnectionoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: ContentConnectionsController.sites -->
<a id="contentconnectionscontroller-sites"></a>

## Sites (ContentConnectionsController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/connections/{connection_id}/sites
```

Contract operation: `ContentConnectionsController.sites`.

| SDK | Method |
| --- | --- |
| Python | `source_sites` |
| TypeScript | `contentSources.sites` |
| Java | `client.contentSources.sites` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `connection_id` | path | `PathVar[str]` | Yes | Not specified |
| `q` | query | `QueryParam[str]` | Yes | Not specified |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceLocationPage`](../models/sourcelocationpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: ContentConnectionsController.drives -->
<a id="contentconnectionscontroller-drives"></a>

## Drives (ContentConnectionsController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/connections/{connection_id}/drives
```

Contract operation: `ContentConnectionsController.drives`.

| SDK | Method |
| --- | --- |
| Python | `source_drives` |
| TypeScript | `contentSources.drives` |
| Java | `client.contentSources.drives` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `connection_id` | path | `PathVar[str]` | Yes | Not specified |
| `site_id` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceLocationPage`](../models/sourcelocationpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: ContentConnectionsController.children -->
<a id="contentconnectionscontroller-children"></a>

## Children (ContentConnectionsController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/connections/{connection_id}/children
```

Contract operation: `ContentConnectionsController.children`.

| SDK | Method |
| --- | --- |
| Python | `source_children` |
| TypeScript | `contentSources.children` |
| Java | `client.contentSources.children` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `connection_id` | path | `PathVar[str]` | Yes | Not specified |
| `drive_id` | query | `QueryParam[str]` | Yes | Not specified |
| `folder_id` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceFolderPage`](../models/sourcefolderpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderUpgradeController.start -->
<a id="folderupgradecontroller-start"></a>

## Start (FolderUpgradeController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/upgrade-operations
```

Contract operation: `FolderUpgradeController.start`.

| SDK | Method |
| --- | --- |
| Python | `start_folder_upgrade` |
| TypeScript | `contentSources.startFolderUpgrade` |
| Java | `client.contentSources.startFolderUpgrade` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[FolderExistingPolicyReviewInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`FolderExistingPolicyReviewInput`](../models/folderexistingpolicyreviewinput.md) |
| Response schema | [`FolderUpgradeOutput`](../models/folderupgradeoutput.md) |
| Success status | `202` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderUpgradeController.status -->
<a id="folderupgradecontroller-status"></a>

## Status (FolderUpgradeController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/upgrade-operations/{operation_id}
```

Contract operation: `FolderUpgradeController.status`.

| SDK | Method |
| --- | --- |
| Python | `folder_upgrade_status` |
| TypeScript | `contentSources.folderUpgradeStatus` |
| Java | `client.contentSources.folderUpgradeStatus` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[UUID]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FolderUpgradeOutput`](../models/folderupgradeoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderUpgradeController.items -->
<a id="folderupgradecontroller-items"></a>

## Items (FolderUpgradeController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/upgrade-operations/{operation_id}/items
```

Contract operation: `FolderUpgradeController.items`.

| SDK | Method |
| --- | --- |
| Python | `folder_upgrade_items` |
| TypeScript | `contentSources.folderUpgradeItems` |
| Java | `client.contentSources.folderUpgradeItems` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FolderUpgradeItemsOutput`](../models/folderupgradeitemsoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderUpgradeController.cancel -->
<a id="folderupgradecontroller-cancel"></a>

## Cancel (FolderUpgradeController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/upgrade-operations/{operation_id}/cancel
```

Contract operation: `FolderUpgradeController.cancel`.

| SDK | Method |
| --- | --- |
| Python | `cancel_folder_upgrade` |
| TypeScript | `contentSources.cancelFolderUpgrade` |
| Java | `client.contentSources.cancelFolderUpgrade` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[UUID]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FolderUpgradeOutput`](../models/folderupgradeoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderUpgradeController.renew -->
<a id="folderupgradecontroller-renew"></a>

## Renew (FolderUpgradeController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/upgrade-operations/{operation_id}/renew
```

Contract operation: `FolderUpgradeController.renew`.

| SDK | Method |
| --- | --- |
| Python | `renew_folder_upgrade` |
| TypeScript | `contentSources.renewFolderUpgrade` |
| Java | `client.contentSources.renewFolderUpgrade` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `body` | body | `Valid[Body[FolderExistingPolicyReviewInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`FolderExistingPolicyReviewInput`](../models/folderexistingpolicyreviewinput.md) |
| Response schema | [`FolderUpgradeOutput`](../models/folderupgradeoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderUpgradeController.review -->
<a id="folderupgradecontroller-review"></a>

## Review (FolderUpgradeController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/upgrade-operations/{operation_id}/review
```

Contract operation: `FolderUpgradeController.review`.

| SDK | Method |
| --- | --- |
| Python | `review_folder_upgrade` |
| TypeScript | `contentSources.reviewFolderUpgrade` |
| Java | `client.contentSources.reviewFolderUpgrade` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `body` | body | `Valid[Body[FolderExistingPolicyReviewInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`FolderExistingPolicyReviewInput`](../models/folderexistingpolicyreviewinput.md) |
| Response schema | [`FolderPolicyOperationOutput`](../models/folderpolicyoperationoutput.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderUpgradeController.apply -->
<a id="folderupgradecontroller-apply"></a>

## Apply (FolderUpgradeController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/upgrade-operations/{operation_id}/apply
```

Contract operation: `FolderUpgradeController.apply`.

| SDK | Method |
| --- | --- |
| Python | `apply_folder_upgrade` |
| TypeScript | `contentSources.applyFolderUpgrade` |
| Java | `client.contentSources.applyFolderUpgrade` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourcePolicyApplyInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourcePolicyApplyInput`](../models/sourcepolicyapplyinput.md) |
| Response schema | [`FolderPolicyOperationOutput`](../models/folderpolicyoperationoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.review_excluded_items -->
<a id="sourcemappingcontroller-review-excluded-items"></a>

## Review excluded items (SourceMappingController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/mapping-reviews/{review_id}/excluded-items
```

Contract operation: `SourceMappingController.review_excluded_items`.

| SDK | Method |
| --- | --- |
| Python | `source_review_excluded_items` |
| TypeScript | `contentSources.reviewExcludedItems` |
| Java | `client.contentSources.reviewExcludedItems` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `review_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceExcludedItemPage`](../models/sourceexcludeditempage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.excluded_items -->
<a id="sourcemappingcontroller-excluded-items"></a>

## Excluded items (SourceMappingController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/excluded-items
```

Contract operation: `SourceMappingController.excluded_items`.

| SDK | Method |
| --- | --- |
| Python | `source_mapping_excluded_items` |
| TypeScript | `contentSources.mappingExcludedItems` |
| Java | `client.contentSources.mappingExcludedItems` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceExcludedItemPage`](../models/sourceexcludeditempage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.replacement_preview -->
<a id="sourcemappingcontroller-replacement-preview"></a>

## Replacement preview (SourceMappingController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/objects/{object_id}/replacement-preview
```

Contract operation: `SourceMappingController.replacement_preview`.

| SDK | Method |
| --- | --- |
| Python | `source_replacement_preview` |
| TypeScript | `contentSources.replacementPreview` |
| Java | `client.contentSources.replacementPreview` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `object_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceReplacementPreviewInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceReplacementPreviewInput`](../models/sourcereplacementpreviewinput.md) |
| Response schema | [`SourceReplacementPreview`](../models/sourcereplacementpreview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.mappings_page -->
<a id="sourcemappingcontroller-mappings-page"></a>

## Mappings page (SourceMappingController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/mappings
```

Contract operation: `SourceMappingController.mappings_page`.

| SDK | Method |
| --- | --- |
| Python | `source_mappings` |
| TypeScript | `contentSources.mappings` |
| Java | `client.contentSources.mappings` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceMappingPage`](../models/sourcemappingpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.get -->
<a id="sourcemappingcontroller-get"></a>

## Get (SourceMappingController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/mappings/{mapping_id}
```

Contract operation: `SourceMappingController.get`.

| SDK | Method |
| --- | --- |
| Python | `source_mapping` |
| TypeScript | `contentSources.mapping` |
| Java | `client.contentSources.mapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceMappingOutput`](../models/sourcemappingoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.runs -->
<a id="sourcemappingcontroller-runs"></a>

## Runs (SourceMappingController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/runs
```

Contract operation: `SourceMappingController.runs`.

| SDK | Method |
| --- | --- |
| Python | `source_mapping_runs` |
| TypeScript | `contentSources.runs` |
| Java | `client.contentSources.runs` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceRunPage`](../models/sourcerunpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.initial_operation -->
<a id="sourcemappingcontroller-initial-operation"></a>

## Initial operation (SourceMappingController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/operations/{operation_id}
```

Contract operation: `SourceMappingController.initial_operation`.

| SDK | Method |
| --- | --- |
| Python | `source_initial_operation` |
| TypeScript | `contentSources.initialOperation` |
| Java | `client.contentSources.initialOperation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[str]` | Yes | Not specified |
| `action` | query | `QueryParam[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceOperationReceipt`](../models/sourceoperationreceipt.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.operation -->
<a id="sourcemappingcontroller-operation"></a>

## Operation (SourceMappingController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/operations/{operation_id}
```

Contract operation: `SourceMappingController.operation`.

| SDK | Method |
| --- | --- |
| Python | `source_operation` |
| TypeScript | `contentSources.operation` |
| Java | `client.contentSources.operation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[str]` | Yes | Not specified |
| `action` | query | `QueryParam[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceOperationReceipt`](../models/sourceoperationreceipt.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.run -->
<a id="sourcemappingcontroller-run"></a>

## Run (SourceMappingController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/runs/{run_id}
```

Contract operation: `SourceMappingController.run`.

| SDK | Method |
| --- | --- |
| Python | `source_run` |
| TypeScript | `contentSources.run` |
| Java | `client.contentSources.run` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `run_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceRunOutput`](../models/sourcerunoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.run_items -->
<a id="sourcemappingcontroller-run-items"></a>

## Run items (SourceMappingController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/runs/{run_id}/items
```

Contract operation: `SourceMappingController.run_items`.

| SDK | Method |
| --- | --- |
| Python | `source_run_items` |
| TypeScript | `contentSources.runItems` |
| Java | `client.contentSources.runItems` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `run_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceRunItemPage`](../models/sourcerunitempage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.cancel -->
<a id="sourcemappingcontroller-cancel"></a>

## Cancel (SourceMappingController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/runs/{run_id}/cancel
```

Contract operation: `SourceMappingController.cancel`.

| SDK | Method |
| --- | --- |
| Python | `cancel_source_run` |
| TypeScript | `contentSources.cancelRun` |
| Java | `client.contentSources.cancelRun` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `run_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.retry -->
<a id="sourcemappingcontroller-retry"></a>

## Retry (SourceMappingController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/runs/{run_id}/retry
```

Contract operation: `SourceMappingController.retry`.

| SDK | Method |
| --- | --- |
| Python | `retry_source_run` |
| TypeScript | `contentSources.retryRun` |
| Java | `client.contentSources.retryRun` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `run_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.review -->
<a id="sourcemappingcontroller-review"></a>

## Review (SourceMappingController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mapping-reviews
```

Contract operation: `SourceMappingController.review`.

| SDK | Method |
| --- | --- |
| Python | `review_source_mapping` |
| TypeScript | `contentSources.reviewMapping` |
| Java | `client.contentSources.reviewMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourcePolicyReviewInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourcePolicyReviewInput`](../models/sourcepolicyreviewinput.md) |
| Response schema | [`SourcePolicyOperationOutput`](../models/sourcepolicyoperationoutput.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.items -->
<a id="sourcemappingcontroller-items"></a>

## Items (SourceMappingController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/mapping-reviews/{review_id}/items
```

Contract operation: `SourceMappingController.items`.

| SDK | Method |
| --- | --- |
| Python | `source_review_items` |
| TypeScript | `contentSources.reviewItems` |
| Java | `client.contentSources.reviewItems` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `review_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceReviewPage`](../models/sourcereviewpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.create -->
<a id="sourcemappingcontroller-create"></a>

## Create (SourceMappingController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mappings
```

Contract operation: `SourceMappingController.create`.

| SDK | Method |
| --- | --- |
| Python | `create_source_mapping` |
| TypeScript | `contentSources.createMapping` |
| Java | `client.contentSources.createMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourcePolicyApplyInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourcePolicyApplyInput`](../models/sourcepolicyapplyinput.md) |
| Response schema | [`SourcePolicyOperationOutput`](../models/sourcepolicyoperationoutput.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.revise -->
<a id="sourcemappingcontroller-revise"></a>

## Revise (SourceMappingController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/reviews
```

Contract operation: `SourceMappingController.revise`.

| SDK | Method |
| --- | --- |
| Python | `revise_source_mapping` |
| TypeScript | `contentSources.reviseMapping` |
| Java | `client.contentSources.reviseMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceExistingPolicyReviewInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceExistingPolicyReviewInput`](../models/sourceexistingpolicyreviewinput.md) |
| Response schema | [`SourcePolicyOperationOutput`](../models/sourcepolicyoperationoutput.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.apply -->
<a id="sourcemappingcontroller-apply"></a>

## Apply (SourceMappingController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/apply
```

Contract operation: `SourceMappingController.apply`.

| SDK | Method |
| --- | --- |
| Python | `apply_source_mapping` |
| TypeScript | `contentSources.applyMapping` |
| Java | `client.contentSources.applyMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourcePolicyApplyInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourcePolicyApplyInput`](../models/sourcepolicyapplyinput.md) |
| Response schema | [`SourcePolicyOperationOutput`](../models/sourcepolicyoperationoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.sync -->
<a id="sourcemappingcontroller-sync"></a>

## Sync (SourceMappingController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/sync
```

Contract operation: `SourceMappingController.sync`.

| SDK | Method |
| --- | --- |
| Python | `sync_source_mapping` |
| TypeScript | `contentSources.syncMapping` |
| Java | `client.contentSources.syncMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.pause -->
<a id="sourcemappingcontroller-pause"></a>

## Pause (SourceMappingController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/pause
```

Contract operation: `SourceMappingController.pause`.

| SDK | Method |
| --- | --- |
| Python | `pause_source_mapping` |
| TypeScript | `contentSources.pauseMapping` |
| Java | `client.contentSources.pauseMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.resume -->
<a id="sourcemappingcontroller-resume"></a>

## Resume (SourceMappingController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/resume
```

Contract operation: `SourceMappingController.resume`.

| SDK | Method |
| --- | --- |
| Python | `resume_source_mapping` |
| TypeScript | `contentSources.resumeMapping` |
| Java | `client.contentSources.resumeMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingController.retire -->
<a id="sourcemappingcontroller-retire"></a>

## Retire (SourceMappingController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/retire
```

Contract operation: `SourceMappingController.retire`.

| SDK | Method |
| --- | --- |
| Python | `retire_source_mapping` |
| TypeScript | `contentSources.retireMapping` |
| Java | `client.contentSources.retireMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.review_excluded_items -->
<a id="foldermappingcontroller-review-excluded-items"></a>

## Review excluded items (FolderMappingController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mapping-reviews/{review_id}/excluded-items
```

Contract operation: `FolderMappingController.review_excluded_items`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_review_excluded_items` |
| TypeScript | `contentSources.folderReviewExcludedItems` |
| Java | `client.contentSources.folderReviewExcludedItems` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `review_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceExcludedItemPage`](../models/sourceexcludeditempage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.excluded_items -->
<a id="foldermappingcontroller-excluded-items"></a>

## Excluded items (FolderMappingController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/excluded-items
```

Contract operation: `FolderMappingController.excluded_items`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_mapping_excluded_items` |
| TypeScript | `contentSources.folderMappingExcludedItems` |
| Java | `client.contentSources.folderMappingExcludedItems` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceExcludedItemPage`](../models/sourceexcludeditempage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.replacement_preview -->
<a id="foldermappingcontroller-replacement-preview"></a>

## Replacement preview (FolderMappingController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/objects/{object_id}/replacement-preview
```

Contract operation: `FolderMappingController.replacement_preview`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_replacement_preview` |
| TypeScript | `contentSources.folderReplacementPreview` |
| Java | `client.contentSources.folderReplacementPreview` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `object_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceReplacementPreviewInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceReplacementPreviewInput`](../models/sourcereplacementpreviewinput.md) |
| Response schema | [`SourceReplacementPreview`](../models/sourcereplacementpreview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.mappings_page -->
<a id="foldermappingcontroller-mappings-page"></a>

## Mappings page (FolderMappingController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mappings
```

Contract operation: `FolderMappingController.mappings_page`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_mappings` |
| TypeScript | `contentSources.folderMappings` |
| Java | `client.contentSources.folderMappings` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FolderMappingPage`](../models/foldermappingpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.get -->
<a id="foldermappingcontroller-get"></a>

## Get (FolderMappingController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}
```

Contract operation: `FolderMappingController.get`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_mapping` |
| TypeScript | `contentSources.folderMapping` |
| Java | `client.contentSources.folderMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`VersionedMappingOutput`](../models/versionedmappingoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.runs -->
<a id="foldermappingcontroller-runs"></a>

## Runs (FolderMappingController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/runs
```

Contract operation: `FolderMappingController.runs`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_mapping_runs` |
| TypeScript | `contentSources.folderRuns` |
| Java | `client.contentSources.folderRuns` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceRunPage`](../models/sourcerunpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.initial_operation -->
<a id="foldermappingcontroller-initial-operation"></a>

## Initial operation (FolderMappingController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/operations/{operation_id}
```

Contract operation: `FolderMappingController.initial_operation`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_initial_operation` |
| TypeScript | `contentSources.folderInitialOperation` |
| Java | `client.contentSources.folderInitialOperation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[str]` | Yes | Not specified |
| `action` | query | `QueryParam[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FolderOperationReceipt`](../models/folderoperationreceipt.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.operation -->
<a id="foldermappingcontroller-operation"></a>

## Operation (FolderMappingController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/operations/{operation_id}
```

Contract operation: `FolderMappingController.operation`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_operation` |
| TypeScript | `contentSources.folderOperation` |
| Java | `client.contentSources.folderOperation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[str]` | Yes | Not specified |
| `action` | query | `QueryParam[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FolderOperationReceipt`](../models/folderoperationreceipt.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.run -->
<a id="foldermappingcontroller-run"></a>

## Run (FolderMappingController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/runs/{run_id}
```

Contract operation: `FolderMappingController.run`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_run` |
| TypeScript | `contentSources.folderRun` |
| Java | `client.contentSources.folderRun` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `run_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceRunOutput`](../models/sourcerunoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.run_items -->
<a id="foldermappingcontroller-run-items"></a>

## Run items (FolderMappingController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/runs/{run_id}/items
```

Contract operation: `FolderMappingController.run_items`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_run_items` |
| TypeScript | `contentSources.folderRunItems` |
| Java | `client.contentSources.folderRunItems` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `run_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FolderRunItemPage`](../models/folderrunitempage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.cancel -->
<a id="foldermappingcontroller-cancel"></a>

## Cancel (FolderMappingController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/runs/{run_id}/cancel
```

Contract operation: `FolderMappingController.cancel`.

| SDK | Method |
| --- | --- |
| Python | `folder_cancel_source_run` |
| TypeScript | `contentSources.folderCancelRun` |
| Java | `client.contentSources.folderCancelRun` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `run_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.retry -->
<a id="foldermappingcontroller-retry"></a>

## Retry (FolderMappingController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/runs/{run_id}/retry
```

Contract operation: `FolderMappingController.retry`.

| SDK | Method |
| --- | --- |
| Python | `folder_retry_source_run` |
| TypeScript | `contentSources.folderRetryRun` |
| Java | `client.contentSources.folderRetryRun` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `run_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.review -->
<a id="foldermappingcontroller-review"></a>

## Review (FolderMappingController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mapping-reviews
```

Contract operation: `FolderMappingController.review`.

| SDK | Method |
| --- | --- |
| Python | `folder_review_source_mapping` |
| TypeScript | `contentSources.folderReviewMapping` |
| Java | `client.contentSources.folderReviewMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[FolderPolicyReviewInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`FolderPolicyReviewInput`](../models/folderpolicyreviewinput.md) |
| Response schema | [`FolderPolicyOperationOutput`](../models/folderpolicyoperationoutput.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.items -->
<a id="foldermappingcontroller-items"></a>

## Items (FolderMappingController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mapping-reviews/{review_id}/items
```

Contract operation: `FolderMappingController.items`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_review_items` |
| TypeScript | `contentSources.folderReviewItems` |
| Java | `client.contentSources.folderReviewItems` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `review_id` | path | `PathVar[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `25` |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FolderReviewPage`](../models/folderreviewpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.create -->
<a id="foldermappingcontroller-create"></a>

## Create (FolderMappingController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings
```

Contract operation: `FolderMappingController.create`.

| SDK | Method |
| --- | --- |
| Python | `folder_create_source_mapping` |
| TypeScript | `contentSources.folderCreateMapping` |
| Java | `client.contentSources.folderCreateMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourcePolicyApplyInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourcePolicyApplyInput`](../models/sourcepolicyapplyinput.md) |
| Response schema | [`FolderPolicyOperationOutput`](../models/folderpolicyoperationoutput.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.revise -->
<a id="foldermappingcontroller-revise"></a>

## Revise (FolderMappingController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/reviews
```

Contract operation: `FolderMappingController.revise`.

| SDK | Method |
| --- | --- |
| Python | `folder_revise_source_mapping` |
| TypeScript | `contentSources.folderReviseMapping` |
| Java | `client.contentSources.folderReviseMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[VersionedExistingPolicyReviewInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`VersionedExistingPolicyReviewInput`](../models/versionedexistingpolicyreviewinput.md) |
| Response schema | [`FolderPolicyOperationOutput`](../models/folderpolicyoperationoutput.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.apply -->
<a id="foldermappingcontroller-apply"></a>

## Apply (FolderMappingController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/apply
```

Contract operation: `FolderMappingController.apply`.

| SDK | Method |
| --- | --- |
| Python | `folder_apply_source_mapping` |
| TypeScript | `contentSources.folderApplyMapping` |
| Java | `client.contentSources.folderApplyMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourcePolicyApplyInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourcePolicyApplyInput`](../models/sourcepolicyapplyinput.md) |
| Response schema | [`FolderPolicyOperationOutput`](../models/folderpolicyoperationoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.sync -->
<a id="foldermappingcontroller-sync"></a>

## Sync (FolderMappingController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/sync
```

Contract operation: `FolderMappingController.sync`.

| SDK | Method |
| --- | --- |
| Python | `folder_sync_source_mapping` |
| TypeScript | `contentSources.folderSyncMapping` |
| Java | `client.contentSources.folderSyncMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.pause -->
<a id="foldermappingcontroller-pause"></a>

## Pause (FolderMappingController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/pause
```

Contract operation: `FolderMappingController.pause`.

| SDK | Method |
| --- | --- |
| Python | `folder_pause_source_mapping` |
| TypeScript | `contentSources.folderPauseMapping` |
| Java | `client.contentSources.folderPauseMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.resume -->
<a id="foldermappingcontroller-resume"></a>

## Resume (FolderMappingController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/resume
```

Contract operation: `FolderMappingController.resume`.

| SDK | Method |
| --- | --- |
| Python | `folder_resume_source_mapping` |
| TypeScript | `contentSources.folderResumeMapping` |
| Java | `client.contentSources.folderResumeMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingController.retire -->
<a id="foldermappingcontroller-retire"></a>

## Retire (FolderMappingController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mappings/{mapping_id}/retire
```

Contract operation: `FolderMappingController.retire`.

| SDK | Method |
| --- | --- |
| Python | `folder_retire_source_mapping` |
| TypeScript | `contentSources.folderRetireMapping` |
| Java | `client.contentSources.folderRetireMapping` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `mapping_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceControlInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceControlInput`](../models/sourcecontrolinput.md) |
| Response schema | [`SourceControlOutput`](../models/sourcecontroloutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingValidationController.owned -->
<a id="foldermappingvalidationcontroller-owned"></a>

## Owned (FolderMappingValidationController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mapping-validations
```

Contract operation: `FolderMappingValidationController.owned`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_preparations` |
| TypeScript | `contentSources.folderPreparations` |
| Java | `client.contentSources.folderPreparations` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `limit` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourcePreparationPage`](../models/sourcepreparationpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingValidationController.discard -->
<a id="foldermappingvalidationcontroller-discard"></a>

## Discard (FolderMappingValidationController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mapping-validations/{validation_id}/discard
```

Contract operation: `FolderMappingValidationController.discard`.

| SDK | Method |
| --- | --- |
| Python | `folder_discard_source_preparation` |
| TypeScript | `contentSources.folderDiscardPreparation` |
| Java | `client.contentSources.folderDiscardPreparation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `validation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceMappingValidationAbandonInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceMappingValidationAbandonInput`](../models/sourcemappingvalidationabandoninput.md) |
| Response schema | [`SourcePreparationSummary`](../models/sourcepreparationsummary.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingValidationController.begin -->
<a id="foldermappingvalidationcontroller-begin"></a>

## Begin (FolderMappingValidationController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mapping-validations
```

Contract operation: `FolderMappingValidationController.begin`.

| SDK | Method |
| --- | --- |
| Python | `folder_begin_source_mapping_validation` |
| TypeScript | `contentSources.folderBeginValidation` |
| Java | `client.contentSources.folderBeginValidation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[VersionedMappingValidationInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`VersionedMappingValidationInput`](../models/versionedmappingvalidationinput.md) |
| Response schema | [`SourceMappingValidationOutput`](../models/sourcemappingvalidationoutput.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingValidationController.receipt -->
<a id="foldermappingvalidationcontroller-receipt"></a>

## Receipt (FolderMappingValidationController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mapping-validations/operations/{operation_id}
```

Contract operation: `FolderMappingValidationController.receipt`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_mapping_validation_receipt` |
| TypeScript | `contentSources.folderValidationReceipt` |
| Java | `client.contentSources.folderValidationReceipt` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[UUID]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceMappingValidationOutput`](../models/sourcemappingvalidationoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingValidationController.status -->
<a id="foldermappingvalidationcontroller-status"></a>

## Status (FolderMappingValidationController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mapping-validations/{validation_id}
```

Contract operation: `FolderMappingValidationController.status`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_mapping_validation` |
| TypeScript | `contentSources.folderValidation` |
| Java | `client.contentSources.folderValidation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `validation_id` | path | `PathVar[UUID]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceMappingValidationOutput`](../models/sourcemappingvalidationoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingValidationController.advance -->
<a id="foldermappingvalidationcontroller-advance"></a>

## Advance (FolderMappingValidationController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mapping-validations/{validation_id}/continue
```

Contract operation: `FolderMappingValidationController.advance`.

| SDK | Method |
| --- | --- |
| Python | `folder_advance_source_mapping_validation` |
| TypeScript | `contentSources.folderAdvanceValidation` |
| Java | `client.contentSources.folderAdvanceValidation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `validation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceMappingValidationContinueInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceMappingValidationContinueInput`](../models/sourcemappingvalidationcontinueinput.md) |
| Response schema | [`SourceMappingValidationOutput`](../models/sourcemappingvalidationoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingValidationController.items -->
<a id="foldermappingvalidationcontroller-items"></a>

## Items (FolderMappingValidationController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/mapping-validations/{validation_id}/items
```

Contract operation: `FolderMappingValidationController.items`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_mapping_validation_items` |
| TypeScript | `contentSources.folderValidationItems` |
| Java | `client.contentSources.folderValidationItems` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `validation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `limit` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FolderValidationItemPage`](../models/foldervalidationitempage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderMappingValidationController.abandon -->
<a id="foldermappingvalidationcontroller-abandon"></a>

## Abandon (FolderMappingValidationController)

```http
POST /api/v2/tenants/{tenant_id}/content-sources/mapping-validations/{validation_id}/abandon
```

Contract operation: `FolderMappingValidationController.abandon`.

| SDK | Method |
| --- | --- |
| Python | `folder_abandon_source_mapping_validation` |
| TypeScript | `contentSources.folderAbandonValidation` |
| Java | `client.contentSources.folderAbandonValidation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `validation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceMappingValidationAbandonInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceMappingValidationAbandonInput`](../models/sourcemappingvalidationabandoninput.md) |
| Response schema | [`SourceMappingValidationOutput`](../models/sourcemappingvalidationoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FolderCapabilitiesController.get -->
<a id="foldercapabilitiescontroller-get"></a>

## Get (FolderCapabilitiesController)

```http
GET /api/v2/tenants/{tenant_id}/content-sources/capabilities
```

Contract operation: `FolderCapabilitiesController.get`.

| SDK | Method |
| --- | --- |
| Python | `folder_source_capabilities` |
| TypeScript | `contentSources.folderCapabilities` |
| Java | `client.contentSources.folderCapabilities` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FolderCapabilitiesOutput`](../models/foldercapabilitiesoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingValidationController.owned -->
<a id="sourcemappingvalidationcontroller-owned"></a>

## Owned (SourceMappingValidationController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/mapping-validations
```

Contract operation: `SourceMappingValidationController.owned`.

| SDK | Method |
| --- | --- |
| Python | `source_preparations` |
| TypeScript | `contentSources.preparations` |
| Java | `client.contentSources.preparations` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `limit` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourcePreparationPage`](../models/sourcepreparationpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingValidationController.discard -->
<a id="sourcemappingvalidationcontroller-discard"></a>

## Discard (SourceMappingValidationController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mapping-validations/{validation_id}/discard
```

Contract operation: `SourceMappingValidationController.discard`.

| SDK | Method |
| --- | --- |
| Python | `discard_source_preparation` |
| TypeScript | `contentSources.discardPreparation` |
| Java | `client.contentSources.discardPreparation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `validation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceMappingValidationAbandonInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceMappingValidationAbandonInput`](../models/sourcemappingvalidationabandoninput.md) |
| Response schema | [`SourcePreparationSummary`](../models/sourcepreparationsummary.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingValidationController.begin -->
<a id="sourcemappingvalidationcontroller-begin"></a>

## Begin (SourceMappingValidationController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mapping-validations
```

Contract operation: `SourceMappingValidationController.begin`.

| SDK | Method |
| --- | --- |
| Python | `begin_source_mapping_validation` |
| TypeScript | `contentSources.beginValidation` |
| Java | `client.contentSources.beginValidation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceMappingValidationInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceMappingValidationInput`](../models/sourcemappingvalidationinput.md) |
| Response schema | [`SourceMappingValidationOutput`](../models/sourcemappingvalidationoutput.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingValidationController.receipt -->
<a id="sourcemappingvalidationcontroller-receipt"></a>

## Receipt (SourceMappingValidationController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/mapping-validations/operations/{operation_id}
```

Contract operation: `SourceMappingValidationController.receipt`.

| SDK | Method |
| --- | --- |
| Python | `source_mapping_validation_receipt` |
| TypeScript | `contentSources.validationReceipt` |
| Java | `client.contentSources.validationReceipt` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `operation_id` | path | `PathVar[UUID]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceMappingValidationOutput`](../models/sourcemappingvalidationoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingValidationController.status -->
<a id="sourcemappingvalidationcontroller-status"></a>

## Status (SourceMappingValidationController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/mapping-validations/{validation_id}
```

Contract operation: `SourceMappingValidationController.status`.

| SDK | Method |
| --- | --- |
| Python | `source_mapping_validation` |
| TypeScript | `contentSources.validation` |
| Java | `client.contentSources.validation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `validation_id` | path | `PathVar[UUID]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceMappingValidationOutput`](../models/sourcemappingvalidationoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingValidationController.advance -->
<a id="sourcemappingvalidationcontroller-advance"></a>

## Advance (SourceMappingValidationController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mapping-validations/{validation_id}/continue
```

Contract operation: `SourceMappingValidationController.advance`.

| SDK | Method |
| --- | --- |
| Python | `advance_source_mapping_validation` |
| TypeScript | `contentSources.advanceValidation` |
| Java | `client.contentSources.advanceValidation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `validation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceMappingValidationContinueInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceMappingValidationContinueInput`](../models/sourcemappingvalidationcontinueinput.md) |
| Response schema | [`SourceMappingValidationOutput`](../models/sourcemappingvalidationoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingValidationController.items -->
<a id="sourcemappingvalidationcontroller-items"></a>

## Items (SourceMappingValidationController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/mapping-validations/{validation_id}/items
```

Contract operation: `SourceMappingValidationController.items`.

| SDK | Method |
| --- | --- |
| Python | `source_mapping_validation_items` |
| TypeScript | `contentSources.validationItems` |
| Java | `client.contentSources.validationItems` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `validation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `cursor` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `limit` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`SourceMappingValidationItemPage`](../models/sourcemappingvalidationitempage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceMappingValidationController.abandon -->
<a id="sourcemappingvalidationcontroller-abandon"></a>

## Abandon (SourceMappingValidationController)

```http
POST /api/v1/tenants/{tenant_id}/content-sources/mapping-validations/{validation_id}/abandon
```

Contract operation: `SourceMappingValidationController.abandon`.

| SDK | Method |
| --- | --- |
| Python | `abandon_source_mapping_validation` |
| TypeScript | `contentSources.abandonValidation` |
| Java | `client.contentSources.abandonValidation` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `validation_id` | path | `PathVar[UUID]` | Yes | Not specified |
| `body` | body | `Valid[Body[SourceMappingValidationAbandonInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceMappingValidationAbandonInput`](../models/sourcemappingvalidationabandoninput.md) |
| Response schema | [`SourceMappingValidationOutput`](../models/sourcemappingvalidationoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceReaderSelectionController.get -->
<a id="sourcereaderselectioncontroller-get"></a>

## Get (SourceReaderSelectionController)

```http
GET /api/v1/tenants/{tenant_id}/content-sources/reader-selection
```

Contract operation: `SourceReaderSelectionController.get`.

| SDK | Method |
| --- | --- |
| Python | `reader_source_selection` |
| TypeScript | `contentSources.readerSelection` |
| Java | `client.contentSources.readerSelection` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`ReaderSelectionOutput`](../models/readerselectionoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: SourceReaderSelectionController.replace -->
<a id="sourcereaderselectioncontroller-replace"></a>

## Replace (SourceReaderSelectionController)

```http
PUT /api/v1/tenants/{tenant_id}/content-sources/reader-selection
```

Contract operation: `SourceReaderSelectionController.replace`.

| SDK | Method |
| --- | --- |
| Python | `replace_reader_source_selection` |
| TypeScript | `contentSources.replaceReaderSelection` |
| Java | `client.contentSources.replaceReaderSelection` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[ReaderSelectionInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`ReaderSelectionInput`](../models/readerselectioninput.md) |
| Response schema | [`ReaderSelectionOutput`](../models/readerselectionoutput.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.capabilities -->
<a id="filebatchcontroller-capabilities"></a>

## Capabilities (FileBatchController)

```http
GET /api/v1/tenants/{tenant_id}/source-batch-capabilities
```

Contract operation: `FileBatchController.capabilities`.

| SDK | Method |
| --- | --- |
| Python | `file_batch_capabilities` |
| TypeScript | `fileBatches.capabilities` |
| Java | `client.fileBatches.capabilities` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `workspace_id` | query | `QueryParam[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FileBatchCapabilities`](../models/filebatchcapabilities.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.create -->
<a id="filebatchcontroller-create"></a>

## Create (FileBatchController)

```http
POST /api/v1/tenants/{tenant_id}/sources/batches
```

Contract operation: `FileBatchController.create`.

| SDK | Method |
| --- | --- |
| Python | `create_file_batch` |
| TypeScript | `fileBatches.create` |
| Java | `client.fileBatches.create` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[FileBatchCreate]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`FileBatchCreate`](../models/filebatchcreate.md) |
| Response schema | [`FileBatchView`](../models/filebatchview.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `Idempotency-Key (required; caller-supplied stable operation key)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.list -->
<a id="filebatchcontroller-list"></a>

## List (FileBatchController)

```http
GET /api/v1/tenants/{tenant_id}/sources/batches
```

Contract operation: `FileBatchController.list`.

| SDK | Method |
| --- | --- |
| Python | `file_batches` |
| TypeScript | `fileBatches.list` |
| Java | `client.fileBatches.list` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `page` | query | `QueryParam[int]` | No | `1` |
| `page_size` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FileBatchPage`](../models/filebatchpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.get -->
<a id="filebatchcontroller-get"></a>

## Get (FileBatchController)

```http
GET /api/v1/tenants/{tenant_id}/sources/batches/{batch_id}
```

Contract operation: `FileBatchController.get`.

| SDK | Method |
| --- | --- |
| Python | `file_batch` |
| TypeScript | `fileBatches.get` |
| Java | `client.fileBatches.get` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `batch_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FileBatchView`](../models/filebatchview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.items -->
<a id="filebatchcontroller-items"></a>

## Items (FileBatchController)

```http
GET /api/v1/tenants/{tenant_id}/sources/batches/{batch_id}/items
```

Contract operation: `FileBatchController.items`.

| SDK | Method |
| --- | --- |
| Python | `file_batch_items` |
| TypeScript | `fileBatches.items` |
| Java | `client.fileBatches.items` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `batch_id` | path | `PathVar[str]` | Yes | Not specified |
| `page` | query | `QueryParam[int]` | No | `1` |
| `page_size` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FileItemPage`](../models/fileitempage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.content -->
<a id="filebatchcontroller-content"></a>

## Content (FileBatchController)

```http
PUT /api/v1/tenants/{tenant_id}/sources/batches/{batch_id}/items/{item_id}/content
```

Contract operation: `FileBatchController.content`.

| SDK | Method |
| --- | --- |
| Python | `upload_file_batch_item` |
| TypeScript | `fileBatches.upload` |
| Java | `client.fileBatches.upload` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `batch_id` | path | `PathVar[str]` | Yes | Not specified |
| `item_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`BulkFileUpload`](../models/bulkfileupload.md) |
| Response schema | [`StagedFileReceipt`](../models/stagedfilereceipt.md) |
| Success status | `200` |
| Declared encoding | `application/octet-stream` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `Idempotency-Key (required; caller-supplied stable operation key)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.receipt -->
<a id="filebatchcontroller-receipt"></a>

## Receipt (FileBatchController)

```http
GET /api/v1/tenants/{tenant_id}/sources/batches/{batch_id}/items/{item_id}/receipt
```

Contract operation: `FileBatchController.receipt`.

| SDK | Method |
| --- | --- |
| Python | `file_batch_item_receipt` |
| TypeScript | `fileBatches.receipt` |
| Java | `client.fileBatches.receipt` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `batch_id` | path | `PathVar[str]` | Yes | Not specified |
| `item_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`StagedFileReceipt`](../models/stagedfilereceipt.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.submit -->
<a id="filebatchcontroller-submit"></a>

## Submit (FileBatchController)

```http
POST /api/v1/tenants/{tenant_id}/sources/batches/{batch_id}/submit
```

Contract operation: `FileBatchController.submit`.

| SDK | Method |
| --- | --- |
| Python | `submit_file_batch` |
| TypeScript | `fileBatches.submit` |
| Java | `client.fileBatches.submit` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `batch_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[BulkAction]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`BulkAction`](../models/bulkaction.md) |
| Response schema | [`FileBatchView`](../models/filebatchview.md) |
| Success status | `202` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `Idempotency-Key (required; caller-supplied stable operation key)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.cancel -->
<a id="filebatchcontroller-cancel"></a>

## Cancel (FileBatchController)

```http
POST /api/v1/tenants/{tenant_id}/sources/batches/{batch_id}/cancel
```

Contract operation: `FileBatchController.cancel`.

| SDK | Method |
| --- | --- |
| Python | `cancel_file_batch` |
| TypeScript | `fileBatches.cancel` |
| Java | `client.fileBatches.cancel` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `batch_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[BulkAction]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`BulkAction`](../models/bulkaction.md) |
| Response schema | [`FileBatchView`](../models/filebatchview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `Idempotency-Key (required; caller-supplied stable operation key)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.reconcile -->
<a id="filebatchcontroller-reconcile"></a>

## Reconcile (FileBatchController)

```http
POST /api/v1/tenants/{tenant_id}/sources/batches/{batch_id}/items/{item_id}/reconcile
```

Contract operation: `FileBatchController.reconcile`.

| SDK | Method |
| --- | --- |
| Python | `reconcile_file_batch_item` |
| TypeScript | `fileBatches.reconcile` |
| Java | `client.fileBatches.reconcile` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `batch_id` | path | `PathVar[str]` | Yes | Not specified |
| `item_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[BulkAction]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`BulkAction`](../models/bulkaction.md) |
| Response schema | [`FileBatchView`](../models/filebatchview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `Idempotency-Key (required; caller-supplied stable operation key)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.recover_original -->
<a id="filebatchcontroller-recover-original"></a>

## Recover original (FileBatchController)

```http
POST /api/v1/tenants/{tenant_id}/sources/batches/{batch_id}/items/{item_id}/original/reconcile
```

Contract operation: `FileBatchController.recover_original`.

| SDK | Method |
| --- | --- |
| Python | `reconcile_file_batch_original` |
| TypeScript | `fileBatches.recoverOriginal` |
| Java | `client.fileBatches.recoverOriginal` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `batch_id` | path | `PathVar[str]` | Yes | Not specified |
| `item_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[BulkAction]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`BulkAction`](../models/bulkaction.md) |
| Response schema | [`FileBatchView`](../models/filebatchview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `Idempotency-Key (required; caller-supplied stable operation key)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.processing_recovery -->
<a id="filebatchcontroller-processing-recovery"></a>

## Processing recovery (FileBatchController)

```http
GET /api/v1/tenants/{tenant_id}/sources/batches/{batch_id}/items/{item_id}/recovery
```

Contract operation: `FileBatchController.processing_recovery`.

| SDK | Method |
| --- | --- |
| Python | `file_batch_processing_recovery` |
| TypeScript | `fileBatches.processingRecovery` |
| Java | `client.fileBatches.processingRecovery` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `batch_id` | path | `PathVar[str]` | Yes | Not specified |
| `item_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`FileRecoveryView`](../models/filerecoveryview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: FileBatchController.recover_processing -->
<a id="filebatchcontroller-recover-processing"></a>

## Recover processing (FileBatchController)

```http
POST /api/v1/tenants/{tenant_id}/sources/batches/{batch_id}/items/{item_id}/recover
```

Contract operation: `FileBatchController.recover_processing`.

| SDK | Method |
| --- | --- |
| Python | `recover_file_batch_processing` |
| TypeScript | `fileBatches.recoverProcessing` |
| Java | `client.fileBatches.recoverProcessing` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `batch_id` | path | `PathVar[str]` | Yes | Not specified |
| `item_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[BulkRecoveryAction]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`BulkRecoveryAction`](../models/bulkrecoveryaction.md) |
| Response schema | [`FileBatchView`](../models/filebatchview.md) |
| Success status | `202` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `Idempotency-Key (required; caller-supplied stable operation key)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeController.upload -->
<a id="knowledgecontroller-upload"></a>

## Upload (KnowledgeController)

```http
POST /api/v1/tenants/{tenant_id}/sources/upload
```

Contract operation: `KnowledgeController.upload`.

| SDK | Method |
| --- | --- |
| Python | `upload` |
| TypeScript | `sources.uploadFile` |
| Java | `client.sources.upload` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SourceUpload`](../models/sourceupload.md) |
| Response schema | [`UploadResponse`](../models/uploadresponse.md) |
| Success status | `201` |
| Declared encoding | `multipart/form-data` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeController.schema -->
<a id="knowledgecontroller-schema"></a>

## Schema (KnowledgeController)

```http
GET /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/schema
```

Contract operation: `KnowledgeController.schema`.

| SDK | Method |
| --- | --- |
| Python | `schema` |
| TypeScript | `dataset.schema` |
| Java | `client.datasets.schema` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`DatasetSchema`](../models/datasetschema.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeController.lineage -->
<a id="knowledgecontroller-lineage"></a>

## Lineage (KnowledgeController)

```http
GET /api/v1/tenants/{tenant_id}/lineage
```

Contract operation: `KnowledgeController.lineage`.

| SDK | Method |
| --- | --- |
| Python | `lineage` |
| TypeScript | `lineage` |
| Java | `client.knowledge.lineage` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `asset_id` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`Lineage`](../models/lineage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeController.document_chunks -->
<a id="knowledgecontroller-document-chunks"></a>

## Document chunks (KnowledgeController)

```http
GET /api/v1/tenants/{tenant_id}/documents/{document_id}/chunks
```

Contract operation: `KnowledgeController.document_chunks`.

| SDK | Method |
| --- | --- |
| Python | `document_chunks` |
| TypeScript | `documents.chunks` |
| Java | `client.documents.chunks` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `offset` | query | `QueryParam[int]` | No | `0` |
| `limit` | query | `QueryParam[int]` | No | `50` |
| `page` | query | `QueryParam[int` &#124; `None]` | No | `null` |
| `section` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `q` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`DocumentChunks`](../models/documentchunks.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeController.document_original -->
<a id="knowledgecontroller-document-original"></a>

## Document original (KnowledgeController)

```http
GET /api/v1/tenants/{tenant_id}/documents/{document_id}/original
```

Contract operation: `KnowledgeController.document_original`.

| SDK | Method |
| --- | --- |
| Python | `document_download` |
| TypeScript | `documents.download` |
| Java | `client.documents.original` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`BinaryDownload`](../models/binarydownload.md) |
| Success status | `200` |
| Declared encoding | `binary` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: ContentController.reingest_document -->
<a id="contentcontroller-reingest-document"></a>

## Reingest document (ContentController)

```http
POST /api/v1/tenants/{tenant_id}/documents/{document_id}/reingest
```

Contract operation: `ContentController.reingest_document`.

| SDK | Method |
| --- | --- |
| Python | `reingest_document` |
| TypeScript | `documents.reingest` |
| Java | `client.documents.reingest` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[DocumentReingestInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`DocumentReingestInput`](../models/documentreingestinput.md) |
| Response schema | [`ContentUpdate`](../models/contentupdate.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `If-Match (unquoted digest/snapshot helper argument; quoted wire header)`
- `X-Koinon-Source-Version (optional UUID paired with extraction)`
- `X-Koinon-Extraction (optional ingestion UUID paired with source version)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: ContentController.reingest_table -->
<a id="contentcontroller-reingest-table"></a>

## Reingest table (ContentController)

```http
POST /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/reingest
```

Contract operation: `ContentController.reingest_table`.

| SDK | Method |
| --- | --- |
| Python | `reingest_table` |
| TypeScript | `dataset.reingestTable` |
| Java | `client.datasets.reingestTable` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[TableReingestInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`TableReingestInput`](../models/tablereingestinput.md) |
| Response schema | [`ContentUpdate`](../models/contentupdate.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `If-Match (unquoted digest/snapshot helper argument; quoted wire header)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: ContentController.document -->
<a id="contentcontroller-document"></a>

## Document (ContentController)

```http
POST /api/v1/tenants/{tenant_id}/documents/{document_id}/content
```

Contract operation: `ContentController.document`.

| SDK | Method |
| --- | --- |
| Python | `replace_document` |
| TypeScript | `documents.replace` |
| Java | `client.documents.replace` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`DocumentReplacement`](../models/documentreplacement.md) |
| Response schema | [`ContentUpdate`](../models/contentupdate.md) |
| Success status | `201` |
| Declared encoding | `multipart/form-data` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `If-Match (unquoted digest/snapshot helper argument; quoted wire header)`
- `X-Koinon-Source-Version (optional UUID paired with extraction)`
- `X-Koinon-Extraction (optional ingestion UUID paired with source version)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: ContentController.table -->
<a id="contentcontroller-table"></a>

## Table (ContentController)

```http
POST /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/content
```

Contract operation: `ContentController.table`.

| SDK | Method |
| --- | --- |
| Python | `replace_table` |
| TypeScript | `dataset.replaceTable` |
| Java | `client.datasets.replaceTable` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`TableReplacement`](../models/tablereplacement.md) |
| Response schema | [`ContentUpdate`](../models/contentupdate.md) |
| Success status | `201` |
| Declared encoding | `multipart/form-data` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `If-Match (unquoted digest/snapshot helper argument; quoted wire header)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DatasetFilesController.append -->
<a id="datasetfilescontroller-append"></a>

## Append (DatasetFilesController)

```http
POST /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/files
```

Contract operation: `DatasetFilesController.append`.

| SDK | Method |
| --- | --- |
| Python | `append_dataset_file` |
| TypeScript | `dataset.appendFile` |
| Java | `client.datasets.appendFile` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`DatasetFileUpload`](../models/datasetfileupload.md) |
| Response schema | [`DatasetFileAppendResult`](../models/datasetfileappendresult.md) |
| Success status | `201` |
| Declared encoding | `multipart/form-data` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `Idempotency-Key (required; caller-supplied stable operation key)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryController.versions -->
<a id="documenthistorycontroller-versions"></a>

## Versions (DocumentHistoryController)

```http
GET /api/v1/tenants/{tenant_id}/documents/{document_id}/versions
```

Contract operation: `DocumentHistoryController.versions`.

| SDK | Method |
| --- | --- |
| Python | `document_versions` |
| TypeScript | `documents.versions` |
| Java | `client.documents.versions` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `page` | query | `QueryParam[int]` | No | `1` |
| `page_size` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`DocumentVersionPage`](../models/documentversionpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryController.version -->
<a id="documenthistorycontroller-version"></a>

## Version (DocumentHistoryController)

```http
GET /api/v1/tenants/{tenant_id}/documents/{document_id}/versions/{source_version_id}
```

Contract operation: `DocumentHistoryController.version`.

| SDK | Method |
| --- | --- |
| Python | `document_version` |
| TypeScript | `documents.version` |
| Java | `client.documents.version` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_version_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`DocumentVersion`](../models/documentversion.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryController.extractions -->
<a id="documenthistorycontroller-extractions"></a>

## Extractions (DocumentHistoryController)

```http
GET /api/v1/tenants/{tenant_id}/documents/{document_id}/versions/{source_version_id}/extractions
```

Contract operation: `DocumentHistoryController.extractions`.

| SDK | Method |
| --- | --- |
| Python | `document_extractions` |
| TypeScript | `documents.extractions` |
| Java | `client.documents.extractions` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_version_id` | path | `PathVar[str]` | Yes | Not specified |
| `page` | query | `QueryParam[int]` | No | `1` |
| `page_size` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`DocumentExtractionPage`](../models/documentextractionpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryController.parts -->
<a id="documenthistorycontroller-parts"></a>

## Parts (DocumentHistoryController)

```http
GET /api/v1/tenants/{tenant_id}/documents/{document_id}/versions/{source_version_id}/extractions/{extraction_id}/parts
```

Contract operation: `DocumentHistoryController.parts`.

| SDK | Method |
| --- | --- |
| Python | `document_parts` |
| TypeScript | `documents.parts` |
| Java | `client.documents.parts` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_version_id` | path | `PathVar[str]` | Yes | Not specified |
| `extraction_id` | path | `PathVar[str]` | Yes | Not specified |
| `kind` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `page` | query | `QueryParam[int]` | No | `1` |
| `page_size` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`DocumentPartPage`](../models/documentpartpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryController.part -->
<a id="documenthistorycontroller-part"></a>

## Part (DocumentHistoryController)

```http
GET /api/v1/tenants/{tenant_id}/documents/{document_id}/versions/{source_version_id}/extractions/{extraction_id}/parts/{source_part_id}
```

Contract operation: `DocumentHistoryController.part`.

| SDK | Method |
| --- | --- |
| Python | `document_part` |
| TypeScript | `documents.part` |
| Java | `client.documents.part` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_version_id` | path | `PathVar[str]` | Yes | Not specified |
| `extraction_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_part_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`DocumentPartContent`](../models/documentpartcontent.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryController.original -->
<a id="documenthistorycontroller-original"></a>

## Original (DocumentHistoryController)

```http
GET /api/v1/tenants/{tenant_id}/documents/{document_id}/versions/{source_version_id}/original
```

Contract operation: `DocumentHistoryController.original`.

| SDK | Method |
| --- | --- |
| Python | `document_version_original` |
| TypeScript | `documents.versionOriginal` |
| Java | `client.documents.versionOriginal` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_version_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`BinaryDownload`](../models/binarydownload.md) |
| Success status | `200` |
| Declared encoding | `binary` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryReadController.versions_read -->
<a id="documenthistoryreadcontroller-versions-read"></a>

## Versions read (DocumentHistoryReadController)

```http
POST /api/v1/tenants/{tenant_id}/documents/{document_id}/versions/read
```

Contract operation: `DocumentHistoryReadController.versions_read`.

| SDK | Method |
| --- | --- |
| Python | `read_document_versions` |
| TypeScript | `documents.readVersions` |
| Java | `client.documents.readVersions` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[ReaderPageInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`ReaderPageInput`](../models/readerpageinput.md) |
| Response schema | [`DocumentVersionPage`](../models/documentversionpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryReadController.version_read -->
<a id="documenthistoryreadcontroller-version-read"></a>

## Version read (DocumentHistoryReadController)

```http
POST /api/v1/tenants/{tenant_id}/documents/{document_id}/versions/{source_version_id}/read
```

Contract operation: `DocumentHistoryReadController.version_read`.

| SDK | Method |
| --- | --- |
| Python | `read_document_version` |
| TypeScript | `documents.readVersion` |
| Java | `client.documents.readVersion` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_version_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[ReaderReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`ReaderReadInput`](../models/readerreadinput.md) |
| Response schema | [`DocumentVersion`](../models/documentversion.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryReadController.extractions_read -->
<a id="documenthistoryreadcontroller-extractions-read"></a>

## Extractions read (DocumentHistoryReadController)

```http
POST /api/v1/tenants/{tenant_id}/documents/{document_id}/versions/{source_version_id}/extractions/read
```

Contract operation: `DocumentHistoryReadController.extractions_read`.

| SDK | Method |
| --- | --- |
| Python | `read_document_extractions` |
| TypeScript | `documents.readExtractions` |
| Java | `client.documents.readExtractions` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_version_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[ReaderPageInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`ReaderPageInput`](../models/readerpageinput.md) |
| Response schema | [`DocumentExtractionPage`](../models/documentextractionpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryReadController.parts_read -->
<a id="documenthistoryreadcontroller-parts-read"></a>

## Parts read (DocumentHistoryReadController)

```http
POST /api/v1/tenants/{tenant_id}/documents/{document_id}/versions/{source_version_id}/extractions/{extraction_id}/parts/read
```

Contract operation: `DocumentHistoryReadController.parts_read`.

| SDK | Method |
| --- | --- |
| Python | `read_document_parts` |
| TypeScript | `documents.readParts` |
| Java | `client.documents.readParts` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_version_id` | path | `PathVar[str]` | Yes | Not specified |
| `extraction_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[DocumentPartsReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`DocumentPartsReadInput`](../models/documentpartsreadinput.md) |
| Response schema | [`DocumentPartPage`](../models/documentpartpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryReadController.part_read -->
<a id="documenthistoryreadcontroller-part-read"></a>

## Part read (DocumentHistoryReadController)

```http
POST /api/v1/tenants/{tenant_id}/documents/{document_id}/versions/{source_version_id}/extractions/{extraction_id}/parts/{source_part_id}/read
```

Contract operation: `DocumentHistoryReadController.part_read`.

| SDK | Method |
| --- | --- |
| Python | `read_document_part` |
| TypeScript | `documents.readPart` |
| Java | `client.documents.readPart` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_version_id` | path | `PathVar[str]` | Yes | Not specified |
| `extraction_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_part_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[ReaderReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`ReaderReadInput`](../models/readerreadinput.md) |
| Response schema | [`DocumentPartContent`](../models/documentpartcontent.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: DocumentHistoryReadController.original_read -->
<a id="documenthistoryreadcontroller-original-read"></a>

## Original read (DocumentHistoryReadController)

```http
POST /api/v1/tenants/{tenant_id}/documents/{document_id}/versions/{source_version_id}/original/read
```

Contract operation: `DocumentHistoryReadController.original_read`.

| SDK | Method |
| --- | --- |
| Python | `read_document_version_original` |
| TypeScript | `documents.readVersionOriginal` |
| Java | `client.documents.readVersionOriginal` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `source_version_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[ReaderReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`ReaderReadInput`](../models/readerreadinput.md) |
| Response schema | [`BinaryDownload`](../models/binarydownload.md) |
| Success status | `200` |
| Declared encoding | `binary` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: TableProvenanceController.snapshot -->
<a id="tableprovenancecontroller-snapshot"></a>

## Snapshot (TableProvenanceController)

```http
GET /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/provenance
```

Contract operation: `TableProvenanceController.snapshot`.

| SDK | Method |
| --- | --- |
| Python | `table_provenance` |
| TypeScript | `dataset.tableProvenance` |
| Java | `client.datasets.tableProvenance` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `snapshot_id` | query | `QueryParam[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`TableProvenance`](../models/tableprovenance.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: TableProvenanceController.history -->
<a id="tableprovenancecontroller-history"></a>

## History (TableProvenanceController)

```http
GET /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/snapshots
```

Contract operation: `TableProvenanceController.history`.

| SDK | Method |
| --- | --- |
| Python | `table_snapshots` |
| TypeScript | `dataset.tableSnapshots` |
| Java | `client.datasets.tableSnapshots` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `page` | query | `QueryParam[int]` | No | `1` |
| `page_size` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`TableSnapshotPage`](../models/tablesnapshotpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: TableCoordinateController.manifest -->
<a id="tablecoordinatecontroller-manifest"></a>

## Manifest (TableCoordinateController)

```http
GET /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/coordinates
```

Contract operation: `TableCoordinateController.manifest`.

| SDK | Method |
| --- | --- |
| Python | `table_coordinates` |
| TypeScript | `dataset.tableCoordinates` |
| Java | `client.datasets.tableCoordinates` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `snapshot_id` | query | `QueryParam[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`TableCoordinateManifest`](../models/tablecoordinatemanifest.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: TableCoordinateController.cells -->
<a id="tablecoordinatecontroller-cells"></a>

## Cells (TableCoordinateController)

```http
POST /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/coordinates/cells
```

Contract operation: `TableCoordinateController.cells`.

| SDK | Method |
| --- | --- |
| Python | `table_coordinate_cells` |
| TypeScript | `dataset.tableCoordinateCells` |
| Java | `client.datasets.tableCoordinateCells` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[CoordinateCellRequest]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`CoordinateCellRequest`](../models/coordinatecellrequest.md) |
| Response schema | [`TableCoordinateSelection`](../models/tablecoordinateselection.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: TableCoordinateController.rows -->
<a id="tablecoordinatecontroller-rows"></a>

## Rows (TableCoordinateController)

```http
GET /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/coordinates/rows
```

Contract operation: `TableCoordinateController.rows`.

| SDK | Method |
| --- | --- |
| Python | `table_coordinate_rows` |
| TypeScript | `dataset.tableCoordinateRows` |
| Java | `client.datasets.tableCoordinateRows` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `snapshot_id` | query | `QueryParam[str]` | Yes | Not specified |
| `page` | query | `QueryParam[int]` | No | `1` |
| `page_size` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`TableRowRangePage`](../models/tablerowrangepage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: TableCoordinateController.columns -->
<a id="tablecoordinatecontroller-columns"></a>

## Columns (TableCoordinateController)

```http
GET /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/coordinates/columns
```

Contract operation: `TableCoordinateController.columns`.

| SDK | Method |
| --- | --- |
| Python | `table_coordinate_columns` |
| TypeScript | `dataset.tableCoordinateColumns` |
| Java | `client.datasets.tableCoordinateColumns` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `snapshot_id` | query | `QueryParam[str]` | Yes | Not specified |
| `page` | query | `QueryParam[int]` | No | `1` |
| `page_size` | query | `QueryParam[int]` | No | `25` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`TableColumnBindingPage`](../models/tablecolumnbindingpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: TableProvenanceReadController.snapshot_read -->
<a id="tableprovenancereadcontroller-snapshot-read"></a>

## Snapshot read (TableProvenanceReadController)

```http
POST /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/provenance/read
```

Contract operation: `TableProvenanceReadController.snapshot_read`.

| SDK | Method |
| --- | --- |
| Python | `read_table_provenance` |
| TypeScript | `dataset.readTableProvenance` |
| Java | `client.datasets.readTableProvenance` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SnapshotReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SnapshotReadInput`](../models/snapshotreadinput.md) |
| Response schema | [`TableProvenance`](../models/tableprovenance.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: TableProvenanceReadController.history_read -->
<a id="tableprovenancereadcontroller-history-read"></a>

## History read (TableProvenanceReadController)

```http
POST /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/snapshots/read
```

Contract operation: `TableProvenanceReadController.history_read`.

| SDK | Method |
| --- | --- |
| Python | `read_table_snapshots` |
| TypeScript | `dataset.readTableSnapshots` |
| Java | `client.datasets.readTableSnapshots` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SnapshotHistoryReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SnapshotHistoryReadInput`](../models/snapshothistoryreadinput.md) |
| Response schema | [`TableSnapshotReadPage`](../models/tablesnapshotreadpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: TableProvenanceReadController.manifest_read -->
<a id="tableprovenancereadcontroller-manifest-read"></a>

## Manifest read (TableProvenanceReadController)

```http
POST /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/coordinates/read
```

Contract operation: `TableProvenanceReadController.manifest_read`.

| SDK | Method |
| --- | --- |
| Python | `read_table_coordinates` |
| TypeScript | `dataset.readTableCoordinates` |
| Java | `client.datasets.readTableCoordinates` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SnapshotReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SnapshotReadInput`](../models/snapshotreadinput.md) |
| Response schema | [`TableCoordinateManifest`](../models/tablecoordinatemanifest.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: TableProvenanceReadController.rows_read -->
<a id="tableprovenancereadcontroller-rows-read"></a>

## Rows read (TableProvenanceReadController)

```http
POST /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/coordinates/rows/read
```

Contract operation: `TableProvenanceReadController.rows_read`.

| SDK | Method |
| --- | --- |
| Python | `read_table_coordinate_rows` |
| TypeScript | `dataset.readTableCoordinateRows` |
| Java | `client.datasets.readTableCoordinateRows` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SnapshotPageReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SnapshotPageReadInput`](../models/snapshotpagereadinput.md) |
| Response schema | [`TableRowRangePage`](../models/tablerowrangepage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: TableProvenanceReadController.columns_read -->
<a id="tableprovenancereadcontroller-columns-read"></a>

## Columns read (TableProvenanceReadController)

```http
POST /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/tables/{table_id}/coordinates/columns/read
```

Contract operation: `TableProvenanceReadController.columns_read`.

| SDK | Method |
| --- | --- |
| Python | `read_table_coordinate_columns` |
| TypeScript | `dataset.readTableCoordinateColumns` |
| Java | `client.datasets.readTableCoordinateColumns` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `table_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[SnapshotPageReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`SnapshotPageReadInput`](../models/snapshotpagereadinput.md) |
| Response schema | [`TableColumnBindingPage`](../models/tablecolumnbindingpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeReadController.schema_read -->
<a id="knowledgereadcontroller-schema-read"></a>

## Schema read (KnowledgeReadController)

```http
POST /api/v1/tenants/{tenant_id}/datasets/{dataset_id}/schema/read
```

Contract operation: `KnowledgeReadController.schema_read`.

| SDK | Method |
| --- | --- |
| Python | `read_dataset_schema` |
| TypeScript | `dataset.readSchema` |
| Java | `client.datasets.readSchema` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `dataset_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[ReaderReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`ReaderReadInput`](../models/readerreadinput.md) |
| Response schema | [`DatasetSchema`](../models/datasetschema.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeReadController.lineage_read -->
<a id="knowledgereadcontroller-lineage-read"></a>

## Lineage read (KnowledgeReadController)

```http
POST /api/v1/tenants/{tenant_id}/lineage/read
```

Contract operation: `KnowledgeReadController.lineage_read`.

| SDK | Method |
| --- | --- |
| Python | `read_lineage` |
| TypeScript | `readLineage` |
| Java | `client.knowledge.readLineage` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[LineageReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`LineageReadInput`](../models/lineagereadinput.md) |
| Response schema | [`Lineage`](../models/lineage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeReadController.document_chunks_read -->
<a id="knowledgereadcontroller-document-chunks-read"></a>

## Document chunks read (KnowledgeReadController)

```http
POST /api/v1/tenants/{tenant_id}/documents/{document_id}/chunks/read
```

Contract operation: `KnowledgeReadController.document_chunks_read`.

| SDK | Method |
| --- | --- |
| Python | `read_document_chunks` |
| TypeScript | `documents.readChunks` |
| Java | `client.documents.readChunks` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[DocumentChunksReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`DocumentChunksReadInput`](../models/documentchunksreadinput.md) |
| Response schema | [`DocumentChunks`](../models/documentchunks.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeReadController.document_original_read -->
<a id="knowledgereadcontroller-document-original-read"></a>

## Document original read (KnowledgeReadController)

```http
POST /api/v1/tenants/{tenant_id}/documents/{document_id}/original/read
```

Contract operation: `KnowledgeReadController.document_original_read`.

| SDK | Method |
| --- | --- |
| Python | `read_document_original` |
| TypeScript | `documents.readOriginal` |
| Java | `client.documents.readOriginal` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `document_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[ReaderReadInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`ReaderReadInput`](../models/readerreadinput.md) |
| Response schema | [`BinaryDownload`](../models/binarydownload.md) |
| Success status | `200` |
| Declared encoding | `binary` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).
