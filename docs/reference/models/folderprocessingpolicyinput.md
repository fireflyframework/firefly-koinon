<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# FolderProcessingPolicyInput

[All wire models](index.md)

Model aliases: `FolderProcessingPolicyInput`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `kind` | `string` | Yes | Not specified |
| `routing_revision` | `string` | Yes | Not specified |
| `included_formats` | Array of `string` | Yes | Not specified |

## Model constraints

- Additional properties: not permitted

## Field constraints

### kind

- Exact value: `"by_file_type"`

### routing_revision

- Pattern: `"^[a-f0-9]{64}$"`

### included_formats

- Minimum items: `1`
- Maximum items: `100`
- Each item: Minimum length: `2`
- Each item: Maximum length: `128`
- Each item: Pattern: `"^\\.[a-z0-9]+(?:\\.[a-z0-9]+)?$"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": false,
  "properties": {
    "kind": {
      "const": "by_file_type",
      "title": "Kind",
      "type": "string"
    },
    "routing_revision": {
      "pattern": "^[a-f0-9]{64}$",
      "title": "Routing Revision",
      "type": "string"
    },
    "included_formats": {
      "items": {
        "maxLength": 128,
        "minLength": 2,
        "pattern": "^\\.[a-z0-9]+(?:\\.[a-z0-9]+)?$",
        "type": "string"
      },
      "maxItems": 100,
      "minItems": 1,
      "title": "Included Formats",
      "type": "array"
    }
  },
  "required": [
    "kind",
    "routing_revision",
    "included_formats"
  ],
  "title": "FolderProcessingPolicyInput",
  "type": "object"
}
```
