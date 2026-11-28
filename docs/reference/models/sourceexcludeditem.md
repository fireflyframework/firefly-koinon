<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# SourceExcludedItem

[All wire models](index.md)

Model aliases: `SourceExcludedItem`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `item_id` | `string` | Yes | Not specified |
| `name` | `string` | Yes | Not specified |
| `kind` | `string` | Yes | Not specified |
| `relative_path` | Array of `string` | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### item_id

- Maximum length: `1024`

### name

- Maximum length: `4096`

### kind

- Allowed values: `"file"`, `"folder"`, `"shortcut"`

### relative_path

- Maximum items: `64`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "item_id": {
      "maxLength": 1024,
      "title": "Item Id",
      "type": "string"
    },
    "name": {
      "maxLength": 4096,
      "title": "Name",
      "type": "string"
    },
    "kind": {
      "enum": [
        "file",
        "folder",
        "shortcut"
      ],
      "title": "Kind",
      "type": "string"
    },
    "relative_path": {
      "items": {
        "type": "string"
      },
      "maxItems": 64,
      "title": "Relative Path",
      "type": "array"
    }
  },
  "required": [
    "item_id",
    "name",
    "kind",
    "relative_path"
  ],
  "title": "SourceExcludedItem",
  "type": "object"
}
```
