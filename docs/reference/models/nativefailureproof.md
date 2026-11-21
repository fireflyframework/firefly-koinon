<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# NativeFailureProof

[All wire models](index.md)

Model aliases: `NativeFailureProof`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `version_id` | `string` | Yes | Not specified |
| `event_id` | `string` | Yes | Not specified |
| `failed_at` | `string` | Yes | Not specified |
| `attempt` | `integer` | Yes | Not specified |
| `attempt_started_at` | `string` | Yes | Not specified |

## Model constraints

- Additional properties: not permitted

## Field constraints

### version_id

- Minimum length: `1`
- Maximum length: `64`

### event_id

- Minimum length: `1`
- Maximum length: `64`

### failed_at

- Format: `"date-time"`

### attempt

- Minimum: `1`
- Maximum: `2147483647`

### attempt_started_at

- Format: `"date-time"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": false,
  "properties": {
    "version_id": {
      "maxLength": 64,
      "minLength": 1,
      "title": "Version Id",
      "type": "string"
    },
    "event_id": {
      "maxLength": 64,
      "minLength": 1,
      "title": "Event Id",
      "type": "string"
    },
    "failed_at": {
      "format": "date-time",
      "title": "Failed At",
      "type": "string"
    },
    "attempt": {
      "maximum": 2147483647,
      "minimum": 1,
      "title": "Attempt",
      "type": "integer"
    },
    "attempt_started_at": {
      "format": "date-time",
      "title": "Attempt Started At",
      "type": "string"
    }
  },
  "required": [
    "version_id",
    "event_id",
    "failed_at",
    "attempt",
    "attempt_started_at"
  ],
  "title": "NativeFailureProof",
  "type": "object"
}
```
