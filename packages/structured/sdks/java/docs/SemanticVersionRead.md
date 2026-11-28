

# SemanticVersionRead

Read representation of a flyquery_semantic_versions row.  Field names follow the documented payload (``version_number``, ``metric_id``); the underlying columns are ``version`` / ``parent_id`` and are mapped via validation aliases.

## Properties

| Name | Type | Description | Notes |
|------------ | ------------- | ------------- | -------------|
|**compiledSqlTemplate** | **String** |  |  |
|**createdAt** | **OffsetDateTime** |  |  |
|**createdBy** | **String** |  |  |
|**definitionYaml** | **String** |  |  |
|**id** | **UUID** |  |  |
|**kind** | **String** |  |  |
|**metricId** | **UUID** |  |  |
|**tenantId** | **String** |  |  |
|**versionNumber** | **Integer** |  |  |
|**workspaceId** | **UUID** |  |  |




## Compatibility accessors

The response uses `metric_id` and `version_number`. Existing accessors for `parent_id` and `version` continue to address those values. Deserialization accepts both property names and serialization uses the canonical names.
