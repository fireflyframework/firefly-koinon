<!-- Copyright 2026 Firefly Software Foundation -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# SourceMappingOperational

[All wire models](index.md)

Model aliases: `SourceMappingOperational`.

Type: `object`.

## Fields

Required means the key must be present. Nullable means its value may be `null`; it does not make a required key optional. “Not specified” means the schema declares no default.

| Field | Type | Required | Default |
| --- | --- | --- | --- |
| `observed_at` | `string` | Yes | Not specified |
| `policy_revision` | `integer` | Yes | Not specified |
| `current_run` | [`SourceRunReference`](sourcerunreference.md) or `null` | Yes | Not specified |
| `latest_run` | [`SourceRunReference`](sourcerunreference.md) or `null` | Yes | Not specified |
| `last_complete_check` | [`SourceCheckFact`](sourcecheckfact.md) or `null` | Yes | Not specified |
| `last_successful_sync` | [`SourceCompletionFact`](sourcecompletionfact.md) or `null` | Yes | Not specified |
| `next_check_at` | `string` or `null` | Yes | Not specified |
| `schedule_state` | `string` | Yes | Not specified |
| `dispatch_retry_not_before` | `string` or `null` | Yes | Not specified |
| `status_reason` | `string` or `null` | Yes | Not specified |

## Model constraints

- Additional properties: permitted

## Field constraints

### observed_at

- Format: `"date-time"`

### next_check_at

- anyOf branch 1 (`string`): Format: `"date-time"`

### schedule_state

- Allowed values: `"manual"`, `"scheduled"`, `"paused"`, `"retired"`, `"reconnect_required"`, `"unstarted"`

### dispatch_retry_not_before

- anyOf branch 1 (`string`): Format: `"date-time"`

### status_reason

- anyOf branch 1 (`string`): Allowed values: `"requires_attention"`, `"reconnect_required"`, `"dispatch_delayed"`, `"unknown_outcome"`

## Exact JSON Schema

This is a schema definition, not an example request. It preserves all declared keywords, including constraints not summarized above.

```json
{
  "additionalProperties": true,
  "properties": {
    "observed_at": {
      "format": "date-time",
      "title": "Observed At",
      "type": "string"
    },
    "policy_revision": {
      "title": "Policy Revision",
      "type": "integer"
    },
    "current_run": {
      "anyOf": [
        {
          "$ref": "#/$defs/SourceRunReference"
        },
        {
          "type": "null"
        }
      ]
    },
    "latest_run": {
      "anyOf": [
        {
          "$ref": "#/$defs/SourceRunReference"
        },
        {
          "type": "null"
        }
      ]
    },
    "last_complete_check": {
      "anyOf": [
        {
          "$ref": "#/$defs/SourceCheckFact"
        },
        {
          "type": "null"
        }
      ]
    },
    "last_successful_sync": {
      "anyOf": [
        {
          "$ref": "#/$defs/SourceCompletionFact"
        },
        {
          "type": "null"
        }
      ]
    },
    "next_check_at": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Next Check At"
    },
    "schedule_state": {
      "enum": [
        "manual",
        "scheduled",
        "paused",
        "retired",
        "reconnect_required",
        "unstarted"
      ],
      "title": "Schedule State",
      "type": "string"
    },
    "dispatch_retry_not_before": {
      "anyOf": [
        {
          "format": "date-time",
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Dispatch Retry Not Before"
    },
    "status_reason": {
      "anyOf": [
        {
          "enum": [
            "requires_attention",
            "reconnect_required",
            "dispatch_delayed",
            "unknown_outcome"
          ],
          "type": "string"
        },
        {
          "type": "null"
        }
      ],
      "title": "Status Reason"
    }
  },
  "required": [
    "observed_at",
    "policy_revision",
    "current_run",
    "latest_run",
    "last_complete_check",
    "last_successful_sync",
    "next_check_at",
    "schedule_state",
    "dispatch_retry_not_before",
    "status_reason"
  ],
  "title": "SourceMappingOperational",
  "type": "object"
}
```
