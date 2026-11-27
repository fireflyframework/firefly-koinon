

# IngestCostCents


## Properties

| Name | Type | Description | Notes |
|------------ | ------------- | ------------- | -------------|




## Scalar values

This response wrapper reads JSON strings and numbers. Strings retain their text; numbers use `BigDecimal` without conversion through a floating-point value. Serialization preserves the string or number token kind. Null, object, array, and boolean tokens are rejected.

Use `new IngestCostCents("12.50")` or `new IngestCostCents(new BigDecimal("12.50"))`. `getActualInstance()` returns the scalar. The existing no-argument constructor remains available; call `setActualInstance(value)` to populate it.
