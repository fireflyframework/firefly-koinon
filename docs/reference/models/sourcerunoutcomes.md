<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# SourceRunOutcomes

[All wire models](index.md)

Model aliases: `SourceRunOutcomes`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `scope` | `string` | No | `"authorized_run"` |
| `observed_at` | `string` | Yes | Not specified |
| `complete` | `boolean` | Yes | Not specified |
| `total` | `integer` or `null` | Yes | Not specified |
| `waiting` | `integer` | Yes | Not specified |
| `processing` | `integer` | Yes | Not specified |
| `searchable_files` | `integer` | Yes | Not specified |
| `synchronized_folders` | `integer` | Yes | Not specified |
| `skipped` | `integer` | Yes | Not specified |
| `retired` | `integer` | Yes | Not specified |
| `conflicted` | `integer` | Yes | Not specified |
| `failed` | `integer` | Yes | Not specified |
| `indeterminate` | `integer` | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### scope

- Exact value: `"authorized_run"`

### observed_at

- Format: `"date-time"`

### total

- anyOf branch 1 (`integer`): Minimum: `0`

### waiting

- Minimum: `0`

### processing

- Minimum: `0`

### searchable_files

- Minimum: `0`

### synchronized_folders

- Minimum: `0`

### skipped

- Minimum: `0`

### retired

- Minimum: `0`

### conflicted

- Minimum: `0`

### failed

- Minimum: `0`

### indeterminate

- Minimum: `0`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "scope": {
      "const": "authorized_run",
      "default": "authorized_run",
      "title": "Scope",
      "type": "string"
    },
    "observed_at": {
      "format": "date-time",
      "title": "Observed At",
      "type": "string"
    },
    "complete": {
      "title": "Complete",
      "type": "boolean"
    },
    "total": {
      "anyOf": [
        {
          "minimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Total"
    },
    "waiting": {
      "minimum": 0,
      "title": "Waiting",
      "type": "integer"
    },
    "processing": {
      "minimum": 0,
      "title": "Processing",
      "type": "integer"
    },
    "searchable_files": {
      "minimum": 0,
      "title": "Searchable Files",
      "type": "integer"
    },
    "synchronized_folders": {
      "minimum": 0,
      "title": "Synchronized Folders",
      "type": "integer"
    },
    "skipped": {
      "minimum": 0,
      "title": "Skipped",
      "type": "integer"
    },
    "retired": {
      "minimum": 0,
      "title": "Retired",
      "type": "integer"
    },
    "conflicted": {
      "minimum": 0,
      "title": "Conflicted",
      "type": "integer"
    },
    "failed": {
      "minimum": 0,
      "title": "Failed",
      "type": "integer"
    },
    "indeterminate": {
      "minimum": 0,
      "title": "Indeterminate",
      "type": "integer"
    }
  },
  "required": [
    "observed_at",
    "complete",
    "total",
    "waiting",
    "processing",
    "searchable_files",
    "synchronized_folders",
    "skipped",
    "retired",
    "conflicted",
    "failed",
    "indeterminate"
  ],
  "title": "SourceRunOutcomes",
  "type": "object"
}
```
