<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# FolderMappingPage

[All wire models](index.md)

Model aliases: `FolderMappingPage`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `items` | Array of [`FolderMappingSummary`](foldermappingsummary.md) or [`LegacyMappingSummary`](legacymappingsummary.md) | Yes | Not specified |
| `next_cursor` | `string` or `null` | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### items

- Each item: Discriminator field: `schema_version`
- Each item: For `"1"`: [`LegacyMappingSummary`](legacymappingsummary.md)
- Each item: For `"2"`: [`FolderMappingSummary`](foldermappingsummary.md)

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "items": {
      "items": {
        "discriminator": {
          "mapping": {
            "1": "#/$defs/LegacyMappingSummary",
            "2": "#/$defs/FolderMappingSummary"
          },
          "propertyName": "schema_version"
        },
        "oneOf": [
          {
            "$ref": "#/$defs/FolderMappingSummary"
          },
          {
            "$ref": "#/$defs/LegacyMappingSummary"
          }
        ]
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
    }
  },
  "required": [
    "items",
    "next_cursor"
  ],
  "title": "FolderMappingPage",
  "type": "object"
}
```
