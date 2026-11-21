<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# FolderOperationReceipt

[All wire models](index.md)

Supporting wire definition. It is not a separate public model alias in the canonical manifest.

Type: [`FolderPolicyReceipt`](folderpolicyreceipt.md) or [`SourceControlReceipt`](sourcecontrolreceipt.md).

## Model constraints

- Discriminator field: `kind`
- For `"control"`: [`SourceControlReceipt`](sourcecontrolreceipt.md)
- For `"policy"`: [`FolderPolicyReceipt`](folderpolicyreceipt.md)

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "discriminator": {
    "mapping": {
      "control": "#/$defs/SourceControlReceipt",
      "policy": "#/$defs/FolderPolicyReceipt"
    },
    "propertyName": "kind"
  },
  "oneOf": [
    {
      "$ref": "#/$defs/FolderPolicyReceipt"
    },
    {
      "$ref": "#/$defs/SourceControlReceipt"
    }
  ]
}
```
