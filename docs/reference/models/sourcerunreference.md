<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# SourceRunReference

[All wire models](index.md)

Model aliases: `SourceRunReference`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `id` | `string` | Yes | Not specified |
| `status` | `string` | Yes | Not specified |
| `created_at` | `string` | Yes | Not specified |
| `finished_at` | `string` or `null` | Yes | Not specified |
| `policy_revision` | `integer` | Yes | Not specified |
| `completion_outcome` | `string` or `null` | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### id

- Minimum length: `1`
- Maximum length: `64`

### status

- Allowed values: `"queued"`, `"running"`, `"reconciling"`, `"reconnect_required"`, `"succeeded"`, `"partial"`, `"failed"`, `"cancelled"`

### created_at

- Format: `"date-time"`

### finished_at

- anyOf branch 1 (`string`): Format: `"date-time"`

### completion_outcome

- anyOf branch 1 (`string`): Allowed values: `"changes_applied"`, `"no_changes"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "id": {
      "maxLength": 64,
      "minLength": 1,
      "title": "Id",
      "type": "string"
    },
    "status": {
      "enum": [
        "queued",
        "running",
        "reconciling",
        "reconnect_required",
        "succeeded",
        "partial",
        "failed",
        "cancelled"
      ],
      "title": "Status",
      "type": "string"
    },
    "created_at": {
      "format": "date-time",
      "title": "Created At",
      "type": "string"
    },
    "finished_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Finished At"
    },
    "policy_revision": {
      "title": "Policy Revision",
      "type": "integer"
    },
    "completion_outcome": {
      "anyOf": [
        {
          "enum": [
            "changes_applied",
            "no_changes"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Completion Outcome"
    }
  },
  "required": [
    "id",
    "status",
    "created_at",
    "finished_at",
    "policy_revision",
    "completion_outcome"
  ],
  "title": "SourceRunReference",
  "type": "object"
}
```
