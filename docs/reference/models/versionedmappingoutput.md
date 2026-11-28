<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# VersionedMappingOutput

[All wire models](index.md)

Supporting wire definition. It is not a separate public model alias in the canonical manifest.

Type: [`FolderMappingOutput`](foldermappingoutput.md) or [`LegacyMappingOutput`](legacymappingoutput.md).

## Model constraints

- Discriminator field: `schema_version`
- For `"1"`: [`LegacyMappingOutput`](legacymappingoutput.md)
- For `"2"`: [`FolderMappingOutput`](foldermappingoutput.md)

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "discriminator": {
    "mapping": {
      "1": "#/$defs/LegacyMappingOutput",
      "2": "#/$defs/FolderMappingOutput"
    },
    "propertyName": "schema_version"
  },
  "oneOf": [
    {
      "$ref": "#/$defs/FolderMappingOutput"
    },
    {
      "$ref": "#/$defs/LegacyMappingOutput"
    }
  ]
}
```
