// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.internal;

import static org.junit.jupiter.api.Assertions.*;

import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import org.fireflyframework.koinon.sdk.KoinonClient;
import org.fireflyframework.koinon.sdk.model.*;
import org.junit.jupiter.api.Test;

final class FolderSourcesTest {
  private final JsonCodec codec = new JsonCodec();

  @Test
  void versionedInputsRemainFlatAndResponsesKeepTheirDiscriminants() throws Exception {
    String input = """
        {"schema_version":2,"source_kind":"folder","connection_id":"connection",
         "drive_id":"drive","root_id":"root","recursive":true,"removal_policy":"retire",
         "destination":{"workspace_id":"workspace","project_id":"project","parent_id":"parent"},
         "processing_policy":{"kind":"by_file_type","routing_revision":"revision","included_formats":[".pdf",".xlsx"]},
         "operation_id":"operation"}
        """;
    VersionedMappingValidationInput decoded = codec.decode(input.getBytes(StandardCharsets.UTF_8),
        codec.type(VersionedMappingValidationInput.class));
    assertInstanceOf(FolderMappingValidationInput.class, decoded);
    var wire = codec.tree(codec.encode(decoded));
    assertEquals(2, wire.path("schema_version").asInt());
    assertFalse(wire.has("root"));
    assertFalse(wire.has("mode"));
    assertEquals(".xlsx", wire.path("processing_policy").path("included_formats").get(1).asText());
    VersionedMappingValidationInput legacy = codec.decode("{\"schema_version\":1,\"mode\":\"document\"}".getBytes(StandardCharsets.UTF_8),
        codec.type(VersionedMappingValidationInput.class));
    assertInstanceOf(SourceMappingValidationInput.class, legacy);
    assertEquals(SourcePolicyOperationOutputAction.class,
        SourcePolicyOperationOutput.class.getMethod("action").getReturnType());
    assertEquals(SourcePolicyOperationOutputDisposition.class,
        SourcePolicyOperationOutput.class.getMethod("disposition").getReturnType());
    String receipt = """
        {"kind":"policy","receipt":{"schema":"koinon.source-policy-operation.v2",
         "expected_policy_revision":null,"result_policy_revision":1,"action":"review","disposition":"reviewed"}}
        """;
    FolderOperationReceipt result = codec.decode(receipt.getBytes(StandardCharsets.UTF_8), codec.type(FolderOperationReceipt.class));
    assertInstanceOf(FolderPolicyReceipt.class, result);
    var encoded = codec.tree(codec.encode(result)).path("receipt");
    assertEquals("koinon.source-policy-operation.v2", encoded.path("schema").asText());
    assertTrue(encoded.has("expected_policy_revision"));
    assertTrue(encoded.path("expected_policy_revision").isNull());
  }

  @Test
  void verificationPagesRoundTripHiddenFileAndLastPage() throws Exception {
    var wire = "{\"items\":[{\"state\":\"checking\",\"object_id\":null}],\"next_cursor\":null}";
    var page = codec.decode(wire.getBytes(StandardCharsets.UTF_8), codec.type(FolderUpgradeItemsOutput.class));
    assertEquals(codec.tree(wire.getBytes(StandardCharsets.UTF_8)), codec.tree(codec.encode(page)));
  }

  @Test
  void versionedMethodsRetainMountEscapingAndLegacyFamily() throws Exception {
    var paths = new ArrayList<String>();
    var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    server.createContext("/mount/api", exchange -> {
      paths.add(exchange.getRequestURI().toString());
      byte[] response = "{\"items\":[],\"next_cursor\":null}".getBytes(StandardCharsets.UTF_8);
      exchange.getResponseHeaders().set("Content-Type", "application/json");
      exchange.sendResponseHeaders(200, response.length);
      exchange.getResponseBody().write(response);
      exchange.close();
    });
    server.start();
    try (var client = KoinonClient.builder(URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/mount/api/v1"))
        .bearerToken(() -> "inert").build()) {
      assertTrue(client.contentSources("tenant/a").folderMappings().items().isEmpty());
      assertTrue(client.contentSources("tenant/a").mappings().items().isEmpty());
      assertTrue(client.contentSources("tenant/a").folderMappingsAsync().join().items().isEmpty());
      assertEquals("/mount/api/v2/tenants/tenant%2Fa/content-sources/mappings", paths.get(0));
      assertEquals("/mount/api/v1/tenants/tenant%2Fa/content-sources/mappings", paths.get(1));
      assertEquals(paths.get(0), paths.get(2));
    } finally {
      server.stop(0);
    }
  }
}
