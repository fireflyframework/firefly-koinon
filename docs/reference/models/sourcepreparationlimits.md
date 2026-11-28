<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# SourcePreparationLimits

[All wire models](index.md)

Model aliases: `SourcePreparationLimits`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `max_active_per_owner` | `integer` | Yes | Not specified |
| `max_scan_items` | `integer` | Yes | Not specified |
| `max_lifetime_seconds` | `integer` | Yes | Not specified |
| `lifetime_limited_by_session` | `boolean` | No | `true` |

## Model constraints

- Additional properties: permitted

## Field constraints

### lifetime_limited_by_session

- Exact value: `true`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "max_active_per_owner": {
      "title": "Max Active Per Owner",
      "type": "integer"
    },
    "max_scan_items": {
      "title": "Max Scan Items",
      "type": "integer"
    },
    "max_lifetime_seconds": {
      "title": "Max Lifetime Seconds",
      "type": "integer"
    },
    "lifetime_limited_by_session": {
      "const": true,
      "default": true,
      "title": "Lifetime Limited By Session",
      "type": "boolean"
    }
  },
  "required": [
    "max_active_per_owner",
    "max_scan_items",
    "max_lifetime_seconds"
  ],
  "title": "SourcePreparationLimits",
  "type": "object"
}
```
