<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# RecordedConversationContext

[All wire models](index.md)

Model aliases: `RecordedConversationContext`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `message_ids` | Array of `string` | Yes | Not specified |
| `kind` | `string` | Yes | Not specified |
| `thread_id` | `string` | Yes | Not specified |
| `expected_manifest_revision` | `string` | Yes | Not specified |

## Model constraints

- Additional properties: not permitted

## Field constraints

### message_ids

- Minimum items: `1`
- Maximum items: `200`
- Each item: Minimum length: `1`
- Each item: Maximum length: `64`

### kind

- Exact value: `"conversation"`

### thread_id

- Minimum length: `1`
- Maximum length: `64`

### expected_manifest_revision

- Pattern: `"^[a-f0-9]{64}$"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": false,
  "properties": {
    "message_ids": {
      "items": {
        "maxLength": 64,
        "minLength": 1,
        "type": "string"
      },
      "maxItems": 200,
      "minItems": 1,
      "title": "Message Ids",
      "type": "array"
    },
    "kind": {
      "const": "conversation",
      "title": "Kind",
      "type": "string"
    },
    "thread_id": {
      "maxLength": 64,
      "minLength": 1,
      "title": "Thread Id",
      "type": "string"
    },
    "expected_manifest_revision": {
      "pattern": "^[a-f0-9]{64}$",
      "title": "Expected Manifest Revision",
      "type": "string"
    }
  },
  "required": [
    "message_ids",
    "kind",
    "thread_id",
    "expected_manifest_revision"
  ],
  "title": "RecordedConversationContext",
  "type": "object"
}
```
