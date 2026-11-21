<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# RecordedRunContext

[All wire models](index.md)

Model aliases: `RecordedRunContext`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `kind` | `string` | Yes | Not specified |
| `run_id` | `string` | Yes | Not specified |
| `message_id` | `string` | Yes | Not specified |

## Model constraints

- Additional properties: not permitted

## Field constraints

### kind

- Exact value: `"run"`

### run_id

- Minimum length: `1`
- Maximum length: `64`

### message_id

- Minimum length: `1`
- Maximum length: `64`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": false,
  "properties": {
    "kind": {
      "const": "run",
      "title": "Kind",
      "type": "string"
    },
    "run_id": {
      "maxLength": 64,
      "minLength": 1,
      "title": "Run Id",
      "type": "string"
    },
    "message_id": {
      "maxLength": 64,
      "minLength": 1,
      "title": "Message Id",
      "type": "string"
    }
  },
  "required": [
    "kind",
    "run_id",
    "message_id"
  ],
  "title": "RecordedRunContext",
  "type": "object"
}
```
