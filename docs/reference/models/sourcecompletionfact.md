<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# SourceCompletionFact

[All wire models](index.md)

Model aliases: `SourceCompletionFact`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `run_id` | `string` | Yes | Not specified |
| `policy_revision` | `integer` | Yes | Not specified |
| `finished_at` | `string` | Yes | Not specified |
| `outcome` | `string` | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### run_id

- Minimum length: `1`
- Maximum length: `64`

### finished_at

- Format: `"date-time"`

### outcome

- Allowed values: `"changes_applied"`, `"no_changes"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "run_id": {
      "maxLength": 64,
      "minLength": 1,
      "title": "Run Id",
      "type": "string"
    },
    "policy_revision": {
      "title": "Policy Revision",
      "type": "integer"
    },
    "finished_at": {
      "format": "date-time",
      "title": "Finished At",
      "type": "string"
    },
    "outcome": {
      "enum": [
        "changes_applied",
        "no_changes"
      ],
      "title": "Outcome",
      "type": "string"
    }
  },
  "required": [
    "run_id",
    "policy_revision",
    "finished_at",
    "outcome"
  ],
  "title": "SourceCompletionFact",
  "type": "object"
}
```
