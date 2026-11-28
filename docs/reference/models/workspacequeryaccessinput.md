<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# WorkspaceQueryAccessInput

[All wire models](index.md)

Model aliases: `WorkspaceQueryAccessInput`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `allow_direct_sql` | `boolean` | Yes | Not specified |
| `expected_revision` | `integer` | Yes | Not specified |

## Model constraints

- Additional properties: not permitted

## Field constraints

### expected_revision

- Minimum: `0`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": false,
  "properties": {
    "allow_direct_sql": {
      "title": "Allow Direct Sql",
      "type": "boolean"
    },
    "expected_revision": {
      "minimum": 0,
      "title": "Expected Revision",
      "type": "integer"
    }
  },
  "required": [
    "allow_direct_sql",
    "expected_revision"
  ],
  "title": "WorkspaceQueryAccessInput",
  "type": "object"
}
```
