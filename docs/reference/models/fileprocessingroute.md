<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# FileProcessingRoute

[All wire models](index.md)

Model aliases: `FileProcessingRoute`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `format` | `string` | Yes | Not specified |
| `mode` | `string` | Yes | Not specified |
| `processor_revision` | `string` | Yes | Not specified |

## Model constraints

- Additional properties: not permitted

## Field constraints

### format

- Minimum length: `2`
- Maximum length: `128`
- Pattern: `"^\\.[a-z0-9]+(?:\\.[a-z0-9]+)?$"`

### mode

- Allowed values: `"document"`, `"dataset"`

### processor_revision

- Pattern: `"^[a-f0-9]{64}$"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": false,
  "properties": {
    "format": {
      "maxLength": 128,
      "minLength": 2,
      "pattern": "^\\.[a-z0-9]+(?:\\.[a-z0-9]+)?$",
      "title": "Format",
      "type": "string"
    },
    "mode": {
      "enum": [
        "document",
        "dataset"
      ],
      "title": "Mode",
      "type": "string"
    },
    "processor_revision": {
      "pattern": "^[a-f0-9]{64}$",
      "title": "Processor Revision",
      "type": "string"
    }
  },
  "required": [
    "format",
    "mode",
    "processor_revision"
  ],
  "title": "FileProcessingRoute",
  "type": "object"
}
```
