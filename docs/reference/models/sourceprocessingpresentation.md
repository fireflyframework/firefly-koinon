<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# SourceProcessingPresentation

[All wire models](index.md)

Model aliases: `SourceProcessingPresentation`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `authority` | `string` | No | `"installation"` |
| `revision` | `string` | Yes | Not specified |
| `mode` | `string` | Yes | Not specified |
| `available` | `boolean` | Yes | Not specified |
| `formats` | Array of `string` | Yes | Not specified |
| `limits` | [`SourceProcessingLimits`](sourceprocessinglimits.md) | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### authority

- Exact value: `"installation"`

### revision

- Minimum length: `1`
- Maximum length: `128`

### mode

- Allowed values: `"document"`, `"dataset"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "authority": {
      "const": "installation",
      "default": "installation",
      "title": "Authority",
      "type": "string"
    },
    "revision": {
      "maxLength": 128,
      "minLength": 1,
      "title": "Revision",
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
    "available": {
      "title": "Available",
      "type": "boolean"
    },
    "formats": {
      "items": {
        "type": "string"
      },
      "title": "Formats",
      "type": "array"
    },
    "limits": {
      "$ref": "#/$defs/SourceProcessingLimits"
    }
  },
  "required": [
    "revision",
    "mode",
    "available",
    "formats",
    "limits"
  ],
  "title": "SourceProcessingPresentation",
  "type": "object"
}
```
