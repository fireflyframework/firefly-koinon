<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# VersionedMappingValidationInput

[All wire models](index.md)

Model aliases: `VersionedMappingValidationInput`.

Type: [`FolderMappingValidationInput`](foldermappingvalidationinput.md) or [`SourceMappingValidationInput`](sourcemappingvalidationinput.md).

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "anyOf": [
    {
      "$ref": "#/$defs/FolderMappingValidationInput"
    },
    {
      "$ref": "#/$defs/SourceMappingValidationInput"
    }
  ],
  "title": "VersionedMappingValidationInput"
}
```
