<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# SourceReviewRootPresentation

[All wire models](index.md)

Model aliases: `SourceReviewRootPresentation`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `name` | `string` | Yes | Not specified |
| `relative_path` | Array of `string` | Yes | Not specified |
| `item_id` | `string` | Yes | Not specified |
| `kind` | `string` | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### name

- Maximum length: `4096`

### relative_path

- Maximum items: `256`

### item_id

- Maximum length: `1024`

### kind

- Allowed values: `"file"`, `"folder"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "name": {
      "maxLength": 4096,
      "title": "Name",
      "type": "string"
    },
    "relative_path": {
      "items": {
        "type": "string"
      },
      "maxItems": 256,
      "title": "Relative Path",
      "type": "array"
    },
    "item_id": {
      "maxLength": 1024,
      "title": "Item Id",
      "type": "string"
    },
    "kind": {
      "enum": [
        "file",
        "folder"
      ],
      "title": "Kind",
      "type": "string"
    }
  },
  "required": [
    "name",
    "relative_path",
    "item_id",
    "kind"
  ],
  "title": "SourceReviewRootPresentation",
  "type": "object"
}
```
