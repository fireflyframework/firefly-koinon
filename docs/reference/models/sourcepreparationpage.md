<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# SourcePreparationPage

[All wire models](index.md)

Model aliases: `SourcePreparationPage`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `items` | Array of [`SourcePreparationSummary`](sourcepreparationsummary.md) | Yes | Not specified |
| `next_cursor` | `string` or `null` | Yes | Not specified |
| `limits` | [`SourcePreparationLimits`](sourcepreparationlimits.md) | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "items": {
      "items": {
        "$ref": "#/$defs/SourcePreparationSummary"
      },
      "title": "Items",
      "type": "array"
    },
    "next_cursor": {
      "anyOf": [
        {
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Next Cursor"
    },
    "limits": {
      "$ref": "#/$defs/SourcePreparationLimits"
    }
  },
  "required": [
    "items",
    "next_cursor",
    "limits"
  ],
  "title": "SourcePreparationPage",
  "type": "object"
}
```
