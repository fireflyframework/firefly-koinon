<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# RecordedShareContext

[All wire models](index.md)

Model aliases: `RecordedShareContext`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `message_ids` | Array of `string` | Yes | Not specified |
| `kind` | `string` | Yes | Not specified |
| `share_id` | `string` | Yes | Not specified |
| `expected_revision` | `string` | Yes | Not specified |
| `reader_source_connections` | Array of [`ReaderSourceSelection`](readersourceselection.md) or `null` | Yes | Not specified |

## Model constraints

- Additional properties: not permitted

## Field constraints

### message_ids

- Minimum items: `1`
- Maximum items: `200`
- Each item: Minimum length: `1`
- Each item: Maximum length: `64`

### kind

- Exact value: `"share"`

### share_id

- Minimum length: `1`
- Maximum length: `64`

### expected_revision

- Pattern: `"^[a-f0-9]{64}$"`

### reader_source_connections

- anyOf branch 1 (Array of [`ReaderSourceSelection`](readersourceselection.md)): Maximum items: `100`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": false,
  "properties": {
    "message_ids": {
      "items": {
        "maxLength": 64,
        "minLength": 1,
        "type": "string"
      },
      "maxItems": 200,
      "minItems": 1,
      "title": "Message Ids",
      "type": "array"
    },
    "kind": {
      "const": "share",
      "title": "Kind",
      "type": "string"
    },
    "share_id": {
      "maxLength": 64,
      "minLength": 1,
      "title": "Share Id",
      "type": "string"
    },
    "expected_revision": {
      "pattern": "^[a-f0-9]{64}$",
      "title": "Expected Revision",
      "type": "string"
    },
    "reader_source_connections": {
      "anyOf": [
        {
          "items": {
            "$ref": "#/$defs/ReaderSourceSelection"
          },
          "maxItems": 100,
          "type": "array"
        },
        {
          "type": "null"
        }
      ],
      "title": "Reader Source Connections"
    }
  },
  "required": [
    "message_ids",
    "kind",
    "share_id",
    "expected_revision",
    "reader_source_connections"
  ],
  "title": "RecordedShareContext",
  "type": "object"
}
```
