# flyquery_sdk.VersionApi

All URIs are relative to *http://localhost*

Method | HTTP request | Description
------------- | ------------- | -------------
[**version_read**](VersionApi.md#version_read) | **GET** /api/v1/version | Return service name + CalVer version tag.


# **version_read**
> Dict[str, object] version_read(x_tenant_id, x_workspace_id, x_correlation_id=x_correlation_id)

Return service name + CalVer version tag.

### Example

* Api Key Authentication (WorkspaceContext):
* Api Key Authentication (TenantContext):

```python
import asyncio
import os

from flyquery_sdk import ApiClient, Configuration
from flyquery_sdk.api import VersionApi


async def main():
    async with ApiClient(Configuration(host=os.environ["FLYQUERY_URL"])) as client:
        api = VersionApi(client)
        result = await api.version_read(os.environ["FLYQUERY_TENANT_ID"], os.environ["FLYQUERY_WORKSPACE_ID"], _request_timeout=15.0)
        print(result)


asyncio.run(main())
```



### Parameters


Name | Type | Description  | Notes
------------- | ------------- | ------------- | -------------
 **x_tenant_id** | **str**| Tenant slug. Required on every non-agent endpoint -- bounds the row-level security policy and appears in every audit event. Must match the JWT tenant claim if Authorization is also present. | 
 **x_workspace_id** | **str**| Workspace identifier. Accepts either the workspace UUID or its slug -- the slug form lets SDKs avoid carrying UUIDs around. Used to scope every query, ingest, and schema KB operation. | 
 **x_correlation_id** | **UUID**| Optional client-supplied correlation id. The service uses this in every log line and downstream call. If absent the service mints a new UUID and echoes it in the response header. | [optional] 

### Return type

**Dict[str, object]**

### Authorization

[WorkspaceContext](../README.md#WorkspaceContext), [TenantContext](../README.md#TenantContext)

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
