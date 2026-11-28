// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package com.firefly.flyquery;

import static org.junit.jupiter.api.Assertions.*;
import com.firefly.flyquery.api.*;
import com.firefly.flyquery.model.PaginatedSemanticVersionRead;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.*;
import org.junit.jupiter.api.Test;

class HistoryPaginationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(5);
    private static void assertPage(PaginatedSemanticVersionRead page, String kind) {
        assertNotNull(page);
        assertEquals(7, page.getTotal());
        assertEquals(1, page.getItems().size());
        var row = page.getItems().getFirst();
        assertEquals(new UUID(0, 3), row.getParentId());
        assertEquals(7, row.getVersion());
        assertEquals(row.getParentId(), row.getMetricId());
        assertEquals(row.getVersion(), row.getVersionNumber());
        assertEquals(kind, row.getKind());
        assertEquals(new UUID(0, 1), row.getId());
        assertEquals(new UUID(0, 2), row.getWorkspaceId());
        assertEquals("name: revenue", row.getDefinitionYaml());
        assertNull(row.getCompiledSqlTemplate());
    }
    @Test
    void legacyModelAccessorsWriteCanonicalFields() throws Exception {
        var row = new com.firefly.flyquery.model.SemanticVersionRead().parentId(new UUID(0, 3)).version(7);
        row.setParentId(new UUID(0, 4));
        row.setVersion(8);
        var mapper = new ApiClient().getObjectMapper();
        var payload = mapper.readTree(mapper.writeValueAsString(row));
        assertEquals(new UUID(0, 4).toString(), payload.get("metric_id").asText());
        assertEquals(8, payload.get("version_number").asInt());
        assertFalse(payload.has("parent_id"));
        assertFalse(payload.has("version"));
        var legacy = mapper.readValue(
            "{\"parent_id\":\"00000000-0000-0000-0000-000000000005\",\"version\":9}",
            com.firefly.flyquery.model.SemanticVersionRead.class);
        assertEquals(new UUID(0, 5), legacy.getMetricId());
        assertEquals(9, legacy.getVersionNumber());
    }

    @Test
    void historyOverloadsPreserveHeadersAndTransmitPagination() throws Exception {
        List<String> paths = Collections.synchronizedList(new ArrayList<>());
        List<String> identities = Collections.synchronizedList(new ArrayList<>());
        List<String> correlations = Collections.synchronizedList(new ArrayList<>());
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", exchange -> {
            paths.add(exchange.getRequestURI().toString());
            var headers = exchange.getRequestHeaders();
            identities.add(headers.getFirst("X-Agent-Token") != null
                ? headers.getFirst("X-Agent-Token")
                : headers.getFirst("X-Tenant-Id") + "/" + headers.getFirst("X-Workspace-Id"));
            correlations.add(headers.getFirst("X-Correlation-Id"));
            String kind = exchange.getRequestURI().getPath().contains("dimensions") ? "dimension" : "metric";
            byte[] response = ("""
                {"items":[{"id":"00000000-0000-0000-0000-000000000001",
                "tenant_id":"fixture","workspace_id":"00000000-0000-0000-0000-000000000002",
                "kind":"%s","metric_id":"00000000-0000-0000-0000-000000000003",
                "version_number":7,"definition_yaml":"name: revenue","compiled_sql_template":null,
                "created_by":"fixture-user","created_at":"2026-11-27T00:00:00Z"}],
                "total":7,"limit":2,"offset":3}
                """.formatted(kind)).getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, response.length);
            try (var body = exchange.getResponseBody()) { body.write(response); }
            exchange.close();
        });
        server.start();
        try {
            ApiClient client = new ApiClient();
            client.setBasePath("http://127.0.0.1:" + server.getAddress().getPort());
            UUID correlation = UUID.randomUUID();
            var semanticDimensionsApi = new SemanticDimensionsApi(client);
            assertPage(semanticDimensionsApi.history("record", "fixture", "workspace", correlation).block(TIMEOUT), "dimension");
            assertPage(semanticDimensionsApi.historyWithHttpInfo("record", "fixture", "workspace", correlation).block(TIMEOUT).getBody(), "dimension");
            assertPage(semanticDimensionsApi.historyWithResponseSpec("record", "fixture", "workspace", correlation).bodyToMono(PaginatedSemanticVersionRead.class).block(TIMEOUT), "dimension");
            assertPage(semanticDimensionsApi.history("record", "fixture", "workspace", correlation, 2, 3).block(TIMEOUT), "dimension");
            assertPage(semanticDimensionsApi.historyWithHttpInfo("record", "fixture", "workspace", correlation, 2, 3).block(TIMEOUT).getBody(), "dimension");
            assertPage(semanticDimensionsApi.historyWithResponseSpec("record", "fixture", "workspace", correlation, 2, 3).bodyToMono(PaginatedSemanticVersionRead.class).block(TIMEOUT), "dimension");
            assertEquals(List.of("/api/v1/semantic/dimensions/record/history", "/api/v1/semantic/dimensions/record/history", "/api/v1/semantic/dimensions/record/history",
                "/api/v1/semantic/dimensions/record/history?limit=2&offset=3", "/api/v1/semantic/dimensions/record/history?limit=2&offset=3", "/api/v1/semantic/dimensions/record/history?limit=2&offset=3"), paths.subList(0, 6));
            assertEquals(Collections.nCopies(6, "fixture/workspace"), identities.subList(0, 6));
            var semanticMetricsApi = new SemanticMetricsApi(client);
            assertPage(semanticMetricsApi.history("record", "fixture", "workspace", correlation).block(TIMEOUT), "metric");
            assertPage(semanticMetricsApi.historyWithHttpInfo("record", "fixture", "workspace", correlation).block(TIMEOUT).getBody(), "metric");
            assertPage(semanticMetricsApi.historyWithResponseSpec("record", "fixture", "workspace", correlation).bodyToMono(PaginatedSemanticVersionRead.class).block(TIMEOUT), "metric");
            assertPage(semanticMetricsApi.history("record", "fixture", "workspace", correlation, 2, 3).block(TIMEOUT), "metric");
            assertPage(semanticMetricsApi.historyWithHttpInfo("record", "fixture", "workspace", correlation, 2, 3).block(TIMEOUT).getBody(), "metric");
            assertPage(semanticMetricsApi.historyWithResponseSpec("record", "fixture", "workspace", correlation, 2, 3).bodyToMono(PaginatedSemanticVersionRead.class).block(TIMEOUT), "metric");
            assertEquals(List.of("/api/v1/semantic/metrics/record/history", "/api/v1/semantic/metrics/record/history", "/api/v1/semantic/metrics/record/history",
                "/api/v1/semantic/metrics/record/history?limit=2&offset=3", "/api/v1/semantic/metrics/record/history?limit=2&offset=3", "/api/v1/semantic/metrics/record/history?limit=2&offset=3"), paths.subList(6, 12));
            assertEquals(Collections.nCopies(6, "fixture/workspace"), identities.subList(6, 12));
            var agentSemanticDimensionsApi = new AgentSemanticDimensionsApi(client);
            assertPage(agentSemanticDimensionsApi.history("record", "local-history-token", correlation).block(TIMEOUT), "dimension");
            assertPage(agentSemanticDimensionsApi.historyWithHttpInfo("record", "local-history-token", correlation).block(TIMEOUT).getBody(), "dimension");
            assertPage(agentSemanticDimensionsApi.historyWithResponseSpec("record", "local-history-token", correlation).bodyToMono(PaginatedSemanticVersionRead.class).block(TIMEOUT), "dimension");
            assertPage(agentSemanticDimensionsApi.history("record", "local-history-token", correlation, 2, 3).block(TIMEOUT), "dimension");
            assertPage(agentSemanticDimensionsApi.historyWithHttpInfo("record", "local-history-token", correlation, 2, 3).block(TIMEOUT).getBody(), "dimension");
            assertPage(agentSemanticDimensionsApi.historyWithResponseSpec("record", "local-history-token", correlation, 2, 3).bodyToMono(PaginatedSemanticVersionRead.class).block(TIMEOUT), "dimension");
            assertEquals(List.of("/api/v1/agent/semantic/dimensions/record/history", "/api/v1/agent/semantic/dimensions/record/history", "/api/v1/agent/semantic/dimensions/record/history",
                "/api/v1/agent/semantic/dimensions/record/history?limit=2&offset=3", "/api/v1/agent/semantic/dimensions/record/history?limit=2&offset=3", "/api/v1/agent/semantic/dimensions/record/history?limit=2&offset=3"), paths.subList(12, 18));
            assertEquals(Collections.nCopies(6, "local-history-token"), identities.subList(12, 18));
            var agentSemanticMetricsApi = new AgentSemanticMetricsApi(client);
            assertPage(agentSemanticMetricsApi.history("record", "local-history-token", correlation).block(TIMEOUT), "metric");
            assertPage(agentSemanticMetricsApi.historyWithHttpInfo("record", "local-history-token", correlation).block(TIMEOUT).getBody(), "metric");
            assertPage(agentSemanticMetricsApi.historyWithResponseSpec("record", "local-history-token", correlation).bodyToMono(PaginatedSemanticVersionRead.class).block(TIMEOUT), "metric");
            assertPage(agentSemanticMetricsApi.history("record", "local-history-token", correlation, 2, 3).block(TIMEOUT), "metric");
            assertPage(agentSemanticMetricsApi.historyWithHttpInfo("record", "local-history-token", correlation, 2, 3).block(TIMEOUT).getBody(), "metric");
            assertPage(agentSemanticMetricsApi.historyWithResponseSpec("record", "local-history-token", correlation, 2, 3).bodyToMono(PaginatedSemanticVersionRead.class).block(TIMEOUT), "metric");
            assertEquals(List.of("/api/v1/agent/semantic/metrics/record/history", "/api/v1/agent/semantic/metrics/record/history", "/api/v1/agent/semantic/metrics/record/history",
                "/api/v1/agent/semantic/metrics/record/history?limit=2&offset=3", "/api/v1/agent/semantic/metrics/record/history?limit=2&offset=3", "/api/v1/agent/semantic/metrics/record/history?limit=2&offset=3"), paths.subList(18, 24));
            assertEquals(Collections.nCopies(6, "local-history-token"), identities.subList(18, 24));
            assertEquals(Collections.nCopies(24, correlation.toString()), correlations);
        } finally {
            server.stop(0);
        }
    }
}
