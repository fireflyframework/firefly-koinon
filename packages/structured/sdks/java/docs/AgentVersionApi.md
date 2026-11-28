# AgentVersionApi

All URIs are relative to *http://localhost*

| Method | HTTP request | Description |
|------------- | ------------- | -------------|
| [**versionRead**](AgentVersionApi.md#versionread) | **GET** /api/v1/agent/version | Return service name + CalVer version tag. |



## versionRead

> Mono&lt;Map&lt;String, Object&gt;&gt; versionRead(xAgentToken, xCorrelationId)

Return service name + CalVer version tag.

Requires a valid &#x60;&#x60;X-Agent-Token&#x60;&#x60; with &#x60;&#x60;flyquery.audit:read&#x60;&#x60; scope. Missing or invalid tokens return 401 / 403 respectively.

### Example

```java
import com.firefly.flyquery.ApiClient;
import com.firefly.flyquery.api.AgentVersionApi;
import java.time.Duration;
import java.util.Map;

public class Example {
    public static void main(String[] args) {
        ApiClient client = new ApiClient();
        client.setBasePath(System.getenv("FLYQUERY_URL"));
        AgentVersionApi api = new AgentVersionApi(client);
        Map<String, Object> result = api.versionRead(System.getenv("FLYQUERY_AGENT_TOKEN"), null)
            .block(Duration.ofSeconds(15));
        System.out.println(result);
    }
}
```

### Parameters


| Name | Type | Description  | Notes |
|------------- | ------------- | ------------- | -------------|
| **xAgentToken** | **String**| Machine-to-machine bearer token. Replaces X-Tenant-Id and X-Workspace-Id on agent-tier endpoints -- the token&#39;s claims encode the tenant + workspace + scopes. Issue via &#x60;&#x60;POST /api/v1/agent-tokens&#x60;&#x60;. | |
| **xCorrelationId** | **UUID**| Optional client-supplied correlation id. The service uses this in every log line and downstream call. If absent the service mints a new UUID and echoes it in the response header. | [optional] |

### Return type

**Map&lt;String, Object&gt;**

### Authorization

[AgentToken](../README.md#AgentToken)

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
