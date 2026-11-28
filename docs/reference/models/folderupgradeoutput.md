<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# FolderUpgradeOutput

[All wire models](index.md)

Model aliases: `FolderUpgradeOutput`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `operation_id` | `string` | Yes | Not specified |
| `state` | `string` | Yes | Not specified |
| `total` | `integer` | Yes | Not specified |
| `verified` | `integer` | Yes | Not specified |
| `failed` | `integer` | Yes | Not specified |
| `sealed` | `boolean` | Yes | Not specified |
| `updated_at` | `string` | Yes | Not specified |
| `expires_at` | `string` | Yes | Not specified |
| `issue` | `string` or `null` | No | `null` |
| `object_id` | `string` or `null` | No | `null` |
| `retry_after` | `integer` or `null` | No | `null` |

## Model constraints

- Additional properties: permitted

## Field constraints

### operation_id

- Format: `"uuid"`

### state

- Allowed values: `"enumerating"`, `"verifying"`, `"ready"`, `"applied"`, `"needs_review"`, `"access_required"`, `"canceled"`, `"expired"`

### updated_at

- Format: `"date-time"`

### expires_at

- Format: `"date-time"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "operation_id": {
      "format": "uuid",
      "title": "Operation Id",
      "type": "string"
    },
    "state": {
      "enum": [
        "enumerating",
        "verifying",
        "ready",
        "applied",
        "needs_review",
        "access_required",
        "canceled",
        "expired"
      ],
      "title": "State",
      "type": "string"
    },
    "total": {
      "title": "Total",
      "type": "integer"
    },
    "verified": {
      "title": "Verified",
      "type": "integer"
    },
    "failed": {
      "title": "Failed",
      "type": "integer"
    },
    "sealed": {
      "title": "Sealed",
      "type": "boolean"
    },
    "updated_at": {
      "format": "date-time",
      "title": "Updated At",
      "type": "string"
    },
    "expires_at": {
      "format": "date-time",
      "title": "Expires At",
      "type": "string"
    },
    "issue": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Issue"
    },
    "object_id": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Object Id"
    },
    "retry_after": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Retry After"
    }
  },
  "required": [
    "operation_id",
    "state",
    "total",
    "verified",
    "failed",
    "sealed",
    "updated_at",
    "expires_at"
  ],
  "title": "FolderUpgradeOutput",
  "type": "object"
}
```
