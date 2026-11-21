<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# FolderMappingSummary

[All wire models](index.md)

Model aliases: `FolderMappingSummary`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `id` | `string` | Yes | Not specified |
| `status` | `string` | Yes | Not specified |
| `connection_id` | `string` | Yes | Not specified |
| `policy_revision` | `integer` or `null` | Yes | Not specified |
| `latest_review_revision` | `integer` | Yes | Not specified |
| `control_revision` | `integer` or `null` | Yes | Not specified |
| `next_run_at` | `string` or `null` | Yes | Not specified |
| `presentation` | [`SourceMappingPresentation`](sourcemappingpresentation.md) | Yes | Not specified |
| `operational` | [`SourceMappingOperational`](sourcemappingoperational.md) or `null` | No | `null` |
| `operational_unavailable_reason` | `string` or `null` | No | `null` |
| `schema_version` | `integer` | No | `2` |
| `policy` | [`AcceptedFolderMappingPolicy`](acceptedfoldermappingpolicy.md) | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### id

- Minimum length: `1`
- Maximum length: `64`

### status

- Allowed values: `"reviewed"`, `"active"`, `"paused"`, `"reconnect_required"`, `"retired"`

### connection_id

- Minimum length: `1`
- Maximum length: `64`

### next_run_at

- anyOf branch 1 (`string`): Format: `"date-time"`

### operational_unavailable_reason

- anyOf branch 1 (`string`): Allowed values: `"access_denied"`, `"reconnect_required"`, `"unavailable"`

### schema_version

- Exact value: `2`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "id": {
      "maxLength": 64,
      "minLength": 1,
      "title": "Id",
      "type": "string"
    },
    "status": {
      "enum": [
        "reviewed",
        "active",
        "paused",
        "reconnect_required",
        "retired"
      ],
      "title": "Status",
      "type": "string"
    },
    "connection_id": {
      "maxLength": 64,
      "minLength": 1,
      "title": "Connection Id",
      "type": "string"
    },
    "policy_revision": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Policy Revision"
    },
    "latest_review_revision": {
      "title": "Latest Review Revision",
      "type": "integer"
    },
    "control_revision": {
      "anyOf": [
        {
          "type": "integer"
        },
        {
          "type": "null"
        }
      ],
      "title": "Control Revision"
    },
    "next_run_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Next Run At"
    },
    "presentation": {
      "$ref": "#/$defs/SourceMappingPresentation"
    },
    "operational": {
      "anyOf": [
        {
          "$ref": "#/$defs/SourceMappingOperational"
        },
        {
          "type": "null"
        }
      ],
      "default": null
    },
    "operational_unavailable_reason": {
      "anyOf": [
        {
          "enum": [
            "access_denied",
            "reconnect_required",
            "unavailable"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "default": null,
      "title": "Operational Unavailable Reason"
    },
    "schema_version": {
      "const": 2,
      "default": 2,
      "title": "Schema Version",
      "type": "integer"
    },
    "policy": {
      "$ref": "#/$defs/AcceptedFolderMappingPolicy"
    }
  },
  "required": [
    "id",
    "status",
    "connection_id",
    "policy_revision",
    "latest_review_revision",
    "control_revision",
    "next_run_at",
    "presentation",
    "policy"
  ],
  "title": "FolderMappingSummary",
  "type": "object"
}
```
