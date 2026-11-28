<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Knowledge connections and indexes

[All API areas](index.md)

Use the linked wire models for field constraints. Operation metadata does not enumerate every possible HTTP error or replace current server authorization.

## On this page

- [Observe (KnowledgeAvailabilityController)](#knowledgeavailabilitycontroller-observe) (POST)
- [Processing (KnowledgeAvailabilityController)](#knowledgeavailabilitycontroller-processing) (POST)
- [Roles (KnowledgeConnectionsController)](#knowledgeconnectionscontroller-roles) (GET)
- [List connections (KnowledgeConnectionsController)](#knowledgeconnectionscontroller-list-connections) (GET)
- [Create (KnowledgeConnectionsController)](#knowledgeconnectionscontroller-create) (POST)
- [Update (KnowledgeConnectionsController)](#knowledgeconnectionscontroller-update) (PUT)
- [Get (KnowledgeConnectionsController)](#knowledgeconnectionscontroller-get) (GET)
- [Delete (KnowledgeConnectionsController)](#knowledgeconnectionscontroller-delete) (DELETE)
- [List indexes (KnowledgeIndexesController)](#knowledgeindexescontroller-list-indexes) (GET)
- [Choices (KnowledgeIndexesController)](#knowledgeindexescontroller-choices) (GET)
- [Choice (KnowledgeIndexesController)](#knowledgeindexescontroller-choice) (GET)
- [Get (KnowledgeIndexesController)](#knowledgeindexescontroller-get) (GET)
- [Plan (KnowledgeIndexesController)](#knowledgeindexescontroller-plan) (POST)
- [Create (KnowledgeIndexesController)](#knowledgeindexescontroller-create) (POST)
- [Activate (KnowledgeIndexesController)](#knowledgeindexescontroller-activate) (POST)
- [Cancel (KnowledgeIndexesController)](#knowledgeindexescontroller-cancel) (POST)
- [Resume (KnowledgeIndexesController)](#knowledgeindexescontroller-resume) (POST)
- [Get (WorkspaceQueryAccessController)](#workspacequeryaccesscontroller-get) (GET)
- [Update (WorkspaceQueryAccessController)](#workspacequeryaccesscontroller-update) (PUT)
- [Get (OrganizationKnowledgeController)](#organizationknowledgecontroller-get) (GET)
- [Update (OrganizationKnowledgeController)](#organizationknowledgecontroller-update) (PUT)
- [Create (KnowledgeModeController)](#knowledgemodecontroller-create) (POST)
- [Current (KnowledgeModeController)](#knowledgemodecontroller-current) (GET)
- [Get (KnowledgeModeController)](#knowledgemodecontroller-get) (GET)
- [Targets (KnowledgeModeController)](#knowledgemodecontroller-targets) (GET)
- [Recoveries (KnowledgeModeController)](#knowledgemodecontroller-recoveries) (GET)
- [Cancel (KnowledgeModeController)](#knowledgemodecontroller-cancel) (POST)
- [Retry (KnowledgeModeController)](#knowledgemodecontroller-retry) (POST)

<!-- operation: KnowledgeAvailabilityController.observe -->
<a id="knowledgeavailabilitycontroller-observe"></a>

## Observe (KnowledgeAvailabilityController)

```http
POST /api/v1/tenants/{tenant_id}/catalog/availability
```

Contract operation: `KnowledgeAvailabilityController.observe`.

| SDK | Method |
| --- | --- |
| Python | `knowledge_availability` |
| TypeScript | `availability.observe` |
| Java | `client.catalog.availability` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[AvailabilityRequest]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`AvailabilityRequest`](../models/availabilityrequest.md) |
| Response schema | [`AvailabilityResponse`](../models/availabilityresponse.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeAvailabilityController.processing -->
<a id="knowledgeavailabilitycontroller-processing"></a>

## Processing (KnowledgeAvailabilityController)

```http
POST /api/v1/tenants/{tenant_id}/knowledge-processing
```

Contract operation: `KnowledgeAvailabilityController.processing`.

| SDK | Method |
| --- | --- |
| Python | `knowledge_processing` |
| TypeScript | `availability.processing` |
| Java | `client.catalog.processing` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[ProcessingRequest]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`ProcessingRequest`](../models/processingrequest.md) |
| Response schema | [`ProcessingResponse`](../models/processingresponse.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeConnectionsController.roles -->
<a id="knowledgeconnectionscontroller-roles"></a>

## Roles (KnowledgeConnectionsController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge-roles
```

Contract operation: `KnowledgeConnectionsController.roles`.

| SDK | Method |
| --- | --- |
| Python | `knowledge_roles` |
| TypeScript | `knowledgeConnections.roles` |
| Java | `client.knowledgeConnections.roles` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `workspace_id` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`KnowledgeRoles`](../models/knowledgeroles.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeConnectionsController.list_connections -->
<a id="knowledgeconnectionscontroller-list-connections"></a>

## List connections (KnowledgeConnectionsController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge-connections
```

Contract operation: `KnowledgeConnectionsController.list_connections`.

| SDK | Method |
| --- | --- |
| Python | `knowledge_connections` |
| TypeScript | `knowledgeConnections.list` |
| Java | `client.knowledgeConnections.list` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `workspace_id` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`Page[KnowledgeConnection]`](../models/page-knowledgeconnection.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeConnectionsController.create -->
<a id="knowledgeconnectionscontroller-create"></a>

## Create (KnowledgeConnectionsController)

```http
POST /api/v1/tenants/{tenant_id}/knowledge-connections
```

Contract operation: `KnowledgeConnectionsController.create`.

| SDK | Method |
| --- | --- |
| Python | `create_knowledge_connection` |
| TypeScript | `knowledgeConnections.create` |
| Java | `client.knowledgeConnections.create` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[ConnectionInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`KnowledgeConnectionInput`](../models/knowledgeconnectioninput.md) |
| Response schema | [`KnowledgeConnection`](../models/knowledgeconnection.md) |
| Success status | `201` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeConnectionsController.update -->
<a id="knowledgeconnectionscontroller-update"></a>

## Update (KnowledgeConnectionsController)

```http
PUT /api/v1/tenants/{tenant_id}/knowledge-connections/{connection_id}
```

Contract operation: `KnowledgeConnectionsController.update`.

| SDK | Method |
| --- | --- |
| Python | `update_knowledge_connection` |
| TypeScript | `knowledgeConnections.update` |
| Java | `client.knowledgeConnections.update` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `connection_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[ConnectionInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`KnowledgeConnectionInput`](../models/knowledgeconnectioninput.md) |
| Response schema | [`KnowledgeConnection`](../models/knowledgeconnection.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeConnectionsController.get -->
<a id="knowledgeconnectionscontroller-get"></a>

## Get (KnowledgeConnectionsController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge-connections/{connection_id}
```

Contract operation: `KnowledgeConnectionsController.get`.

| SDK | Method |
| --- | --- |
| Python | `knowledge_connection` |
| TypeScript | `knowledgeConnections.get` |
| Java | `client.knowledgeConnections.get` |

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
| Response schema | [`KnowledgeConnection`](../models/knowledgeconnection.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeConnectionsController.delete -->
<a id="knowledgeconnectionscontroller-delete"></a>

## Delete (KnowledgeConnectionsController)

```http
DELETE /api/v1/tenants/{tenant_id}/knowledge-connections/{connection_id}
```

Contract operation: `KnowledgeConnectionsController.delete`.

| SDK | Method |
| --- | --- |
| Python | `delete_knowledge_connection` |
| TypeScript | `knowledgeConnections.remove` |
| Java | `client.knowledgeConnections.remove` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `connection_id` | path | `PathVar[str]` | Yes | Not specified |
| `expected_revision` | query | `QueryParam[int]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`Deleted`](../models/deleted.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeIndexesController.list_indexes -->
<a id="knowledgeindexescontroller-list-indexes"></a>

## List indexes (KnowledgeIndexesController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge-indexes
```

Contract operation: `KnowledgeIndexesController.list_indexes`.

| SDK | Method |
| --- | --- |
| Python | `knowledge_indexes` |
| TypeScript | `knowledgeIndexes.list` |
| Java | `client.knowledgeIndexes.list` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `workspace_id` | query | `QueryParam[str]` | Yes | Not specified |
| `domain` | query | `QueryParam[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `50` |
| `offset` | query | `QueryParam[int]` | No | `0` |
| `status` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `dimensions` | query | `QueryParam[int` &#124; `None]` | No | `null` |
| `model_id` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `provider_kind` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`IndexPage`](../models/indexpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeIndexesController.choices -->
<a id="knowledgeindexescontroller-choices"></a>

## Choices (KnowledgeIndexesController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge-index-choices
```

Contract operation: `KnowledgeIndexesController.choices`.

| SDK | Method |
| --- | --- |
| Python | `native_index_choices` |
| TypeScript | `knowledgeIndexes.choices` |
| Java | `client.knowledgeIndexes.choices` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `workspace_id` | query | `QueryParam[str]` | Yes | Not specified |
| `domain` | query | `QueryParam[str]` | Yes | Not specified |
| `limit` | query | `QueryParam[int]` | No | `50` |
| `offset` | query | `QueryParam[int]` | No | `0` |
| `status` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `dimensions` | query | `QueryParam[int` &#124; `None]` | No | `null` |
| `model_id` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `provider_kind` | query | `QueryParam[str` &#124; `None]` | No | `null` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`NativeIndexPage`](../models/nativeindexpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeIndexesController.choice -->
<a id="knowledgeindexescontroller-choice"></a>

## Choice (KnowledgeIndexesController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge-index-choices/{choice_id}
```

Contract operation: `KnowledgeIndexesController.choice`.

| SDK | Method |
| --- | --- |
| Python | `native_index_choice` |
| TypeScript | `knowledgeIndexes.choice` |
| Java | `client.knowledgeIndexes.choice` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `choice_id` | path | `PathVar[str]` | Yes | Not specified |
| `workspace_id` | query | `QueryParam[str]` | Yes | Not specified |
| `domain` | query | `QueryParam[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`NativeIndexChoice`](../models/nativeindexchoice.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeIndexesController.get -->
<a id="knowledgeindexescontroller-get"></a>

## Get (KnowledgeIndexesController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge-indexes/{index_id}
```

Contract operation: `KnowledgeIndexesController.get`.

| SDK | Method |
| --- | --- |
| Python | `knowledge_index` |
| TypeScript | `knowledgeIndexes.get` |
| Java | `client.knowledgeIndexes.get` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `index_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`KnowledgeIndexView`](../models/knowledgeindexview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeIndexesController.plan -->
<a id="knowledgeindexescontroller-plan"></a>

## Plan (KnowledgeIndexesController)

```http
POST /api/v1/tenants/{tenant_id}/knowledge-indexes/plan
```

Contract operation: `KnowledgeIndexesController.plan`.

| SDK | Method |
| --- | --- |
| Python | `plan_knowledge_index` |
| TypeScript | `knowledgeIndexes.plan` |
| Java | `client.knowledgeIndexes.plan` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[IndexPlanInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`IndexPlanInput`](../models/indexplaninput.md) |
| Response schema | [`IndexPlanView`](../models/indexplanview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeIndexesController.create -->
<a id="knowledgeindexescontroller-create"></a>

## Create (KnowledgeIndexesController)

```http
POST /api/v1/tenants/{tenant_id}/knowledge-indexes
```

Contract operation: `KnowledgeIndexesController.create`.

| SDK | Method |
| --- | --- |
| Python | `create_knowledge_index` |
| TypeScript | `knowledgeIndexes.create` |
| Java | `client.knowledgeIndexes.create` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[IndexCreateInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`IndexCreateInput`](../models/indexcreateinput.md) |
| Response schema | [`IndexJobView`](../models/indexjobview.md) |
| Success status | `202` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `Idempotency-Key (required; caller-supplied stable operation key)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeIndexesController.activate -->
<a id="knowledgeindexescontroller-activate"></a>

## Activate (KnowledgeIndexesController)

```http
POST /api/v1/tenants/{tenant_id}/knowledge-indexes/{index_id}/activate
```

Contract operation: `KnowledgeIndexesController.activate`.

| SDK | Method |
| --- | --- |
| Python | `activate_knowledge_index` |
| TypeScript | `knowledgeIndexes.activate` |
| Java | `client.knowledgeIndexes.activate` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `index_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[IndexActivateInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`IndexActivateInput`](../models/indexactivateinput.md) |
| Response schema | [`KnowledgeIndexView`](../models/knowledgeindexview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeIndexesController.cancel -->
<a id="knowledgeindexescontroller-cancel"></a>

## Cancel (KnowledgeIndexesController)

```http
POST /api/v1/tenants/{tenant_id}/knowledge-indexes/{index_id}/cancel
```

Contract operation: `KnowledgeIndexesController.cancel`.

| SDK | Method |
| --- | --- |
| Python | `cancel_knowledge_index` |
| TypeScript | `knowledgeIndexes.cancel` |
| Java | `client.knowledgeIndexes.cancel` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `index_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[IndexRevisionInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`IndexRevisionInput`](../models/indexrevisioninput.md) |
| Response schema | [`KnowledgeIndexView`](../models/knowledgeindexview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeIndexesController.resume -->
<a id="knowledgeindexescontroller-resume"></a>

## Resume (KnowledgeIndexesController)

```http
POST /api/v1/tenants/{tenant_id}/knowledge-indexes/{index_id}/resume
```

Contract operation: `KnowledgeIndexesController.resume`.

| SDK | Method |
| --- | --- |
| Python | `resume_knowledge_index` |
| TypeScript | `knowledgeIndexes.resume` |
| Java | `client.knowledgeIndexes.resume` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `index_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[IndexRevisionInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`IndexRevisionInput`](../models/indexrevisioninput.md) |
| Response schema | [`IndexJobView`](../models/indexjobview.md) |
| Success status | `202` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `Idempotency-Key (required; caller-supplied stable operation key)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: WorkspaceQueryAccessController.get -->
<a id="workspacequeryaccesscontroller-get"></a>

## Get (WorkspaceQueryAccessController)

```http
GET /api/v1/tenants/{tenant_id}/workspaces/{workspace_id}/knowledge/query-access
```

Contract operation: `WorkspaceQueryAccessController.get`.

| SDK | Method |
| --- | --- |
| Python | `workspace_query_access` |
| TypeScript | `workspaceQueryAccess.get` |
| Java | `client.organizationKnowledge.workspaceQueryAccess` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `workspace_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`WorkspaceQueryAccess`](../models/workspacequeryaccess.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: WorkspaceQueryAccessController.update -->
<a id="workspacequeryaccesscontroller-update"></a>

## Update (WorkspaceQueryAccessController)

```http
PUT /api/v1/tenants/{tenant_id}/workspaces/{workspace_id}/knowledge/query-access
```

Contract operation: `WorkspaceQueryAccessController.update`.

| SDK | Method |
| --- | --- |
| Python | `update_workspace_query_access` |
| TypeScript | `workspaceQueryAccess.update` |
| Java | `client.organizationKnowledge.updateWorkspaceQueryAccess` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `workspace_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[WorkspaceQueryAccessInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`WorkspaceQueryAccessInput`](../models/workspacequeryaccessinput.md) |
| Response schema | [`WorkspaceQueryAccess`](../models/workspacequeryaccess.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: OrganizationKnowledgeController.get -->
<a id="organizationknowledgecontroller-get"></a>

## Get (OrganizationKnowledgeController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge/settings
```

Contract operation: `OrganizationKnowledgeController.get`.

| SDK | Method |
| --- | --- |
| Python | `organization_knowledge_settings` |
| TypeScript | `organizationKnowledge.get` |
| Java | `client.organizationKnowledge.get` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`OrganizationKnowledgeSettings`](../models/organizationknowledgesettings.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: OrganizationKnowledgeController.update -->
<a id="organizationknowledgecontroller-update"></a>

## Update (OrganizationKnowledgeController)

```http
PUT /api/v1/tenants/{tenant_id}/knowledge/settings
```

Contract operation: `OrganizationKnowledgeController.update`.

| SDK | Method |
| --- | --- |
| Python | `update_organization_knowledge_settings` |
| TypeScript | `organizationKnowledge.update` |
| Java | `client.organizationKnowledge.update` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[OrganizationKnowledgeSettingsInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`OrganizationKnowledgeSettingsInput`](../models/organizationknowledgesettingsinput.md) |
| Response schema | [`OrganizationKnowledgeSettings`](../models/organizationknowledgesettings.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeModeController.create -->
<a id="knowledgemodecontroller-create"></a>

## Create (KnowledgeModeController)

```http
POST /api/v1/tenants/{tenant_id}/knowledge/settings/transitions
```

Contract operation: `KnowledgeModeController.create`.

| SDK | Method |
| --- | --- |
| Python | `create_knowledge_mode_transition` |
| TypeScript | `knowledgeModes.create` |
| Java | `client.knowledgeModes.create` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[OrganizationKnowledgeSettingsInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`OrganizationKnowledgeSettingsInput`](../models/organizationknowledgesettingsinput.md) |
| Response schema | [`KnowledgeModeTransitionView`](../models/knowledgemodetransitionview.md) |
| Success status | `202` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

- `Idempotency-Key (required; caller-supplied stable operation key)`

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeModeController.current -->
<a id="knowledgemodecontroller-current"></a>

## Current (KnowledgeModeController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge/settings/transitions/current
```

Contract operation: `KnowledgeModeController.current`.

| SDK | Method |
| --- | --- |
| Python | `current_knowledge_mode_transition` |
| TypeScript | `knowledgeModes.current` |
| Java | `client.knowledgeModes.current` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`KnowledgeModeCurrentView`](../models/knowledgemodecurrentview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeModeController.get -->
<a id="knowledgemodecontroller-get"></a>

## Get (KnowledgeModeController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge/settings/transitions/{transition_id}
```

Contract operation: `KnowledgeModeController.get`.

| SDK | Method |
| --- | --- |
| Python | `knowledge_mode_transition` |
| TypeScript | `knowledgeModes.get` |
| Java | `client.knowledgeModes.get` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `transition_id` | path | `PathVar[str]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`KnowledgeModeTransitionView`](../models/knowledgemodetransitionview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeModeController.targets -->
<a id="knowledgemodecontroller-targets"></a>

## Targets (KnowledgeModeController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge/settings/transitions/{transition_id}/targets
```

Contract operation: `KnowledgeModeController.targets`.

| SDK | Method |
| --- | --- |
| Python | `knowledge_mode_targets` |
| TypeScript | `knowledgeModes.targets` |
| Java | `client.knowledgeModes.targets` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `transition_id` | path | `PathVar[str]` | Yes | Not specified |
| `after` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `limit` | query | `QueryParam[int]` | No | `50` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`KnowledgeModeTargetPage`](../models/knowledgemodetargetpage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeModeController.recoveries -->
<a id="knowledgemodecontroller-recoveries"></a>

## Recoveries (KnowledgeModeController)

```http
GET /api/v1/tenants/{tenant_id}/knowledge/settings/transitions/{transition_id}/recoveries
```

Contract operation: `KnowledgeModeController.recoveries`.

| SDK | Method |
| --- | --- |
| Python | `knowledge_mode_recoveries` |
| TypeScript | `knowledgeModes.recoveries` |
| Java | `client.knowledgeModes.recoveries` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `transition_id` | path | `PathVar[str]` | Yes | Not specified |
| `after` | query | `QueryParam[str` &#124; `None]` | No | `null` |
| `limit` | query | `QueryParam[int]` | No | `50` |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | No request schema declared |
| Response schema | [`KnowledgeModeRecoveryPage`](../models/knowledgemoderecoverypage.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeModeController.cancel -->
<a id="knowledgemodecontroller-cancel"></a>

## Cancel (KnowledgeModeController)

```http
POST /api/v1/tenants/{tenant_id}/knowledge/settings/transitions/{transition_id}/cancel
```

Contract operation: `KnowledgeModeController.cancel`.

| SDK | Method |
| --- | --- |
| Python | `cancel_knowledge_mode_transition` |
| TypeScript | `knowledgeModes.cancel` |
| Java | `client.knowledgeModes.cancel` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `transition_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[KnowledgeModeRevisionInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`KnowledgeModeRevisionInput`](../models/knowledgemoderevisioninput.md) |
| Response schema | [`KnowledgeModeTransitionView`](../models/knowledgemodetransitionview.md) |
| Success status | `200` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).

<!-- operation: KnowledgeModeController.retry -->
<a id="knowledgemodecontroller-retry"></a>

## Retry (KnowledgeModeController)

```http
POST /api/v1/tenants/{tenant_id}/knowledge/settings/transitions/{transition_id}/retry
```

Contract operation: `KnowledgeModeController.retry`.

| SDK | Method |
| --- | --- |
| Python | `retry_knowledge_mode_transition` |
| TypeScript | `knowledgeModes.retry` |
| Java | `client.knowledgeModes.retry` |

### Parameters

These are the declared path, query, and body arguments. Multipart and binary inputs are described by their request schema below. SDK argument names may follow each language’s conventions.

| Name | Location | Declared type | Required | Default |
| --- | --- | --- | --- | --- |
| `tenant_id` | path | `PathVar[str]` | Yes | Not specified |
| `transition_id` | path | `PathVar[str]` | Yes | Not specified |
| `body` | body | `Valid[Body[KnowledgeModeRevisionInput]]` | Yes | Not specified |

### Request and response

| Contract | Value |
| --- | --- |
| Request schema | [`KnowledgeModeRevisionInput`](../models/knowledgemoderevisioninput.md) |
| Response schema | [`KnowledgeModeTransitionView`](../models/knowledgemodetransitionview.md) |
| Success status | `202` |
| Declared encoding | `application/json` |

Encoding identifies the upload, stream, or download format when applicable; otherwise it is JSON. It is not a declaration that a GET request has a body.

### Headers

No operation-specific headers are declared in the canonical metadata.

Authentication and resource bounds still apply. See [request behavior](../sdk-api.md#request-behavior) and the [SDK runtime reference](../sdk-runtime.md).
