<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# FolderUpgradeItem

[All wire models](index.md)

Model aliases: `FolderUpgradeItem`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `state` | `string` | Yes | Not specified |
| `object_id` | `string` or `null` | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### state

- Allowed values: `"pending"`, `"checking"`, `"retrying"`, `"verified"`, `"stopped"`, `"access_required"`, `"needs_review"`, `"expired"`, `"canceled"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "state": {
      "enum": [
        "pending",
        "checking",
        "retrying",
        "verified",
        "stopped",
        "access_required",
        "needs_review",
        "expired",
        "canceled"
      ],
      "title": "State",
      "type": "string"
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
      "title": "Object Id"
    }
  },
  "required": [
    "state",
    "object_id"
  ],
  "title": "FolderUpgradeItem",
  "type": "object"
}
```
