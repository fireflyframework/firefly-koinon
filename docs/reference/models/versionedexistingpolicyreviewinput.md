<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# VersionedExistingPolicyReviewInput

[All wire models](index.md)

Model aliases: `VersionedExistingPolicyReviewInput`.

Type: [`FolderExistingPolicyReviewInput`](folderexistingpolicyreviewinput.md) or [`SourceExistingPolicyReviewInput`](sourceexistingpolicyreviewinput.md).

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "anyOf": [
    {
      "$ref": "#/$defs/FolderExistingPolicyReviewInput"
    },
    {
      "$ref": "#/$defs/SourceExistingPolicyReviewInput"
    }
  ],
  "title": "VersionedExistingPolicyReviewInput"
}
```
