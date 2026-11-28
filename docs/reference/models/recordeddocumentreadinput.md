<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# RecordedDocumentReadInput

[All wire models](index.md)

Model aliases: `RecordedDocumentReadInput`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `source_reference_id` | `string` | Yes | Not specified |
| `context` | [`RecordedRunContext`](recordedruncontext.md) or [`RecordedConversationContext`](recordedconversationcontext.md) or [`RecordedShareContext`](recordedsharecontext.md) | Yes | Not specified |

## Model constraints

- Additional properties: not permitted

## Field constraints

### source_reference_id

- Minimum length: `1`
- Maximum length: `64`

### context

- Discriminator field: `kind`
- For `"conversation"`: [`RecordedConversationContext`](recordedconversationcontext.md)
- For `"run"`: [`RecordedRunContext`](recordedruncontext.md)
- For `"share"`: [`RecordedShareContext`](recordedsharecontext.md)

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": false,
  "properties": {
    "source_reference_id": {
      "maxLength": 64,
      "minLength": 1,
      "title": "Source Reference Id",
      "type": "string"
    },
    "context": {
      "discriminator": {
        "mapping": {
          "conversation": "#/$defs/RecordedConversationContext",
          "run": "#/$defs/RecordedRunContext",
          "share": "#/$defs/RecordedShareContext"
        },
        "propertyName": "kind"
      },
      "oneOf": [
        {
          "$ref": "#/$defs/RecordedRunContext"
        },
        {
          "$ref": "#/$defs/RecordedConversationContext"
        },
        {
          "$ref": "#/$defs/RecordedShareContext"
        }
      ],
      "title": "Context"
    }
  },
  "required": [
    "source_reference_id",
    "context"
  ],
  "title": "RecordedDocumentReadInput",
  "type": "object"
}
```
