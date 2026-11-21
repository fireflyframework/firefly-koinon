<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# FolderFilePublication

[All wire models](index.md)

Model aliases: `FolderFilePublication`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `remote_version` | `string` | Yes | Not specified |
| `published_at` | `string` | Yes | Not specified |
| `searchable` | `boolean` | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### remote_version

- Minimum length: `1`
- Maximum length: `2048`

### published_at

- Format: `"date-time"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "remote_version": {
      "maxLength": 2048,
      "minLength": 1,
      "title": "Remote Version",
      "type": "string"
    },
    "published_at": {
      "format": "date-time",
      "title": "Published At",
      "type": "string"
    },
    "searchable": {
      "title": "Searchable",
      "type": "boolean"
    }
  },
  "required": [
    "remote_version",
    "published_at",
    "searchable"
  ],
  "title": "FolderFilePublication",
  "type": "object"
}
```
