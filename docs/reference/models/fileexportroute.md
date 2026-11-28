<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# FileExportRoute

[All wire models](index.md)

Model aliases: `FileExportRoute`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `source_mime` | `string` | Yes | Not specified |
| `export_mime` | `string` | Yes | Not specified |
| `format` | `string` | Yes | Not specified |
| `mode` | `string` | Yes | Not specified |

## Model constraints

- Additional properties: not permitted

## Field constraints

### source_mime

- Minimum length: `1`
- Maximum length: `255`

### export_mime

- Minimum length: `1`
- Maximum length: `255`

### format

- Minimum length: `2`
- Maximum length: `128`
- Pattern: `"^\\.[a-z0-9]+(?:\\.[a-z0-9]+)?$"`

### mode

- Allowed values: `"document"`, `"dataset"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": false,
  "properties": {
    "source_mime": {
      "maxLength": 255,
      "minLength": 1,
      "title": "Source Mime",
      "type": "string"
    },
    "export_mime": {
      "maxLength": 255,
      "minLength": 1,
      "title": "Export Mime",
      "type": "string"
    },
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
    }
  },
  "required": [
    "source_mime",
    "export_mime",
    "format",
    "mode"
  ],
  "title": "FileExportRoute",
  "type": "object"
}
```
