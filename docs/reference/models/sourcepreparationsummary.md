<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# SourcePreparationSummary

[All wire models](index.md)

Model aliases: `SourcePreparationSummary`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `validation_id` | `string` | Yes | Not specified |
| `revision` | `integer` | Yes | Not specified |
| `state` | `string` | Yes | Not specified |
| `created_at` | `string` | Yes | Not specified |
| `expires_at` | `string` | Yes | Not specified |
| `can_resume` | `boolean` | Yes | Not specified |
| `can_abandon` | `boolean` | Yes | Not specified |
| `same_session` | `boolean` | Yes | Not specified |
| `recovery_reason` | `string` or `null` | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### validation_id

- Format: `"uuid"`

### state

- Allowed values: `"scanning"`, `"verifying"`, `"checking_changes"`, `"complete"`, `"blocked"`, `"stale"`, `"cleaning"`, `"abandoned"`, `"expired"`

### created_at

- Format: `"date-time"`

### expires_at

- Format: `"date-time"`

### recovery_reason

- anyOf branch 1 (`string`): Allowed values: `"different_session"`, `"expired"`, `"cleaning"`, `"blocked"`, `"unavailable"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "validation_id": {
      "format": "uuid",
      "title": "Validation Id",
      "type": "string"
    },
    "revision": {
      "title": "Revision",
      "type": "integer"
    },
    "state": {
      "enum": [
        "scanning",
        "verifying",
        "checking_changes",
        "complete",
        "blocked",
        "stale",
        "cleaning",
        "abandoned",
        "expired"
      ],
      "title": "State",
      "type": "string"
    },
    "created_at": {
      "format": "date-time",
      "title": "Created At",
      "type": "string"
    },
    "expires_at": {
      "format": "date-time",
      "title": "Expires At",
      "type": "string"
    },
    "can_resume": {
      "title": "Can Resume",
      "type": "boolean"
    },
    "can_abandon": {
      "title": "Can Abandon",
      "type": "boolean"
    },
    "same_session": {
      "title": "Same Session",
      "type": "boolean"
    },
    "recovery_reason": {
      "anyOf": [
        {
          "enum": [
            "different_session",
            "expired",
            "cleaning",
            "blocked",
            "unavailable"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Recovery Reason"
    }
  },
  "required": [
    "validation_id",
    "revision",
    "state",
    "created_at",
    "expires_at",
    "can_resume",
    "can_abandon",
    "same_session",
    "recovery_reason"
  ],
  "title": "SourcePreparationSummary",
  "type": "object"
}
```
