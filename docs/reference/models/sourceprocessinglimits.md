<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# SourceProcessingLimits

[All wire models](index.md)

Model aliases: `SourceProcessingLimits`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `max_file_bytes` | `integer` or `null` | No | `null` |
| `max_batch_bytes` | `integer` or `null` | No | `null` |
| `max_expanded_bytes` | `integer` or `null` | No | `null` |
| `max_processing_seconds` | `integer` or `null` | No | `null` |
| `max_text_bytes` | `integer` or `null` | No | `null` |
| `max_chunks` | `integer` or `null` | No | `null` |

## Model constraints

- Additional properties: permitted

## Field constraints

### max_file_bytes

- anyOf branch 1 (`integer`): Greater than: `0`

### max_batch_bytes

- anyOf branch 1 (`integer`): Greater than: `0`

### max_expanded_bytes

- anyOf branch 1 (`integer`): Greater than: `0`

### max_processing_seconds

- anyOf branch 1 (`integer`): Greater than: `0`

### max_text_bytes

- anyOf branch 1 (`integer`): Greater than: `0`

### max_chunks

- anyOf branch 1 (`integer`): Greater than: `0`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "max_file_bytes": {
      "anyOf": [
        {
          "exclusiveMinimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Max File Bytes"
    },
    "max_batch_bytes": {
      "anyOf": [
        {
          "exclusiveMinimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Max Batch Bytes"
    },
    "max_expanded_bytes": {
      "anyOf": [
        {
          "exclusiveMinimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Max Expanded Bytes"
    },
    "max_processing_seconds": {
      "anyOf": [
        {
          "exclusiveMinimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Max Processing Seconds"
    },
    "max_text_bytes": {
      "anyOf": [
        {
          "exclusiveMinimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Max Text Bytes"
    },
    "max_chunks": {
      "anyOf": [
        {
          "exclusiveMinimum": 0,
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Max Chunks"
    }
  },
  "title": "SourceProcessingLimits",
  "type": "object"
}
```
