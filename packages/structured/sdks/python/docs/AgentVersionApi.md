# flyquery_sdk.AgentVersionApi

All URIs are relative to *http://localhost*

Method | HTTP request | Description
------------- | ------------- | -------------
[**version_read**](AgentVersionApi.md#version_read) | **GET** /api/v1/agent/version | Return service name + CalVer version tag.


# **version_read**
> Dict[str, object] version_read(x_agent_token, x_correlation_id=x_correlation_id)

Return service name + CalVer version tag.

Requires a valid ``X-Agent-Token`` with ``flyquery.audit:read`` scope.
Missing or invalid tokens return 401 / 403 respectively.

### Example

* Api Key Authentication (AgentToken):

```python
import asyncio
import os

from flyquery_sdk import ApiClient, Configuration
from flyquery_sdk.api import AgentVersionApi


async def main():
    async with ApiClient(Configuration(host=os.environ["FLYQUERY_URL"])) as client:
        api = AgentVersionApi(client)
        result = await api.version_read(os.environ["FLYQUERY_AGENT_TOKEN"], _request_timeout=15.0)
        print(result)


asyncio.run(main())
```



### Parameters


Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **x_agent_token** | **str**| Machine-to-machine bearer token. Replaces X-Tenant-Id and X-Workspace-Id on agent-tier endpoints -- the token&#39;s claims encode the tenant + workspace + scopes. Issue via &#x60;&#x60;POST /api/v1/agent-tokens&#x60;&#x60;. | 
 **x_correlation_id** | **UUID**| Optional client-supplied correlation id. The service uses this in every log line and downstream call. If absent the service mints a new UUID and echoes it in the response header. | [optional] 

### Return type

**Dict[str, object]**

### Authorization

[AgentToken](../README.md#AgentToken)

### HTTP request headers

 - **Content-Type**: Not defined
 - **Accept**: application/json

### HTTP response details

| Status code | Description | Response headers |
|-------------|-------------|------------------|
**200** | Successful response |  -  |

[[Back to top]](#) [[Back to API list]](../README.md#documentation-for-api-endpoints) [[Back to Model list]](../README.md#documentation-for-models) [[Back to README]](../README.md)


## Compatible response accessors

### version

Use `version_read` to read the JSON object, or `version_read_with_http_info` to read its body, status, and headers. Existing `version` and `version_with_http_info` calls retain their `None` body contract and original parameters. The HTTP-info method preserves status and headers. `version_without_preload_content` still exposes the raw response.
