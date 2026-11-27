# VersionApi

All URIs are relative to *http://localhost*

| Method | HTTP request | Description |
|------------- | ------------- | -------------|
| [**versionRead**](VersionApi.md#versionread) | **GET** /api/v1/version | Return service name + CalVer version tag. |



## versionRead

> Mono&lt;Map&lt;String, Object&gt;&gt; versionRead(xTenantId, xWorkspaceId, xCorrelationId)

Return service name + CalVer version tag.

### Example

```java
import com.firefly.flyquery.ApiClient;
import com.firefly.flyquery.api.VersionApi;
import java.time.Duration;
import java.util.Map;

public class Example {
    public static void main(String[] args) {
        ApiClient client = new ApiClient();
        client.setBasePath(System.getenv("FLYQUERY_URL"));
        VersionApi api = new VersionApi(client);
        Map<String, Object> result = api.versionRead(System.getenv("FLYQUERY_TENANT_ID"), System.getenv("FLYQUERY_WORKSPACE_ID"), null)
            .block(Duration.ofSeconds(15));
        System.out.println(result);
    }
}
```

### Parameters


| Name | Type | Description  | Notes |
|------------- | ------------- | ------------- | -------------|
| **xTenantId** | **String**| Tenant slug. Required on every non-agent endpoint -- bounds the row-level security policy and appears in every audit event. Must match the JWT tenant claim if Authorization is also present. | |
| **xWorkspaceId** | **String**| Workspace identifier. Accepts either the workspace UUID or its slug -- the slug form lets SDKs avoid carrying UUIDs around. Used to scope every query, ingest, and schema KB operation. | |
| **xCorrelationId** | **UUID**| Optional client-supplied correlation id. The service uses this in every log line and downstream call. If absent the service mints a new UUID and echoes it in the response header. | [optional] |

### Return type

**Map&lt;String, Object&gt;**

### Authorization

[WorkspaceContext](../README.md#WorkspaceContext), [TenantContext](../README.md#TenantContext)

### HTTP request headers

- **Content-Type**: Not defined
- **Accept**: application/json


### HTTP response details
| Status code | Description | Response headers |
|-------------|-------------|------------------|
| **200** | Successful response |  -  |


## Compatible response accessors

### version

Use `versionRead` to read the JSON object, or `versionReadWithHttpInfo` to read its body, status, and headers. Existing `version` and `versionWithHttpInfo` calls retain their `Void` body contract and original parameters. The HTTP-info method preserves status and headers. `versionWithResponseSpec` still exposes the raw response.
