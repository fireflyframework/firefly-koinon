<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# FolderProcessingCapabilities

[All wire models](index.md)

Model aliases: `FolderProcessingCapabilities`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `routing_revision` | `string` | Yes | Not specified |
| `routes` | Array of [`FileProcessingRoute`](fileprocessingroute.md) | Yes | Not specified |
| `processing` | Array of [`SourceProcessingPresentation`](sourceprocessingpresentation.md) | Yes | Not specified |
| `exports` | Array of [`FileExportRoute`](fileexportroute.md) | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### routing_revision

- Pattern: `"^[a-f0-9]{64}$"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "routing_revision": {
      "pattern": "^[a-f0-9]{64}$",
      "title": "Routing Revision",
      "type": "string"
    },
    "routes": {
      "items": {
        "$ref": "#/$defs/FileProcessingRoute"
      },
      "title": "Routes",
      "type": "array"
    },
    "processing": {
      "items": {
        "$ref": "#/$defs/SourceProcessingPresentation"
      },
      "title": "Processing",
      "type": "array"
    },
    "exports": {
      "items": {
        "$ref": "#/$defs/FileExportRoute"
      },
      "title": "Exports",
      "type": "array"
    }
  },
  "required": [
    "routing_revision",
    "routes",
    "processing",
    "exports"
  ],
  "title": "FolderProcessingCapabilities",
  "type": "object"
}
```
