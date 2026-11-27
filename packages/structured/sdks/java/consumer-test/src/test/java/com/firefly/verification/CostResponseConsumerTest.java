// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package com.firefly.verification;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.firefly.flyquery.ApiClient;
import com.firefly.flyquery.api.BillingApi;
import com.firefly.flyquery.api.CostEventsApi;
import com.firefly.flyquery.api.IngestJobsApi;
import com.firefly.flyquery.model.*;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class CostResponseConsumerTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(5);
    private static final String ID = "00000000-0000-0000-0000-000000000001";

    private static void assertScalar(ObjectMapper mapper, String token, Object value) throws Exception {
        assertNotNull(value);
        var exact = new ObjectMapper().enable(DeserializationFeature.USE_BIG_DECIMAL_FOR_FLOATS);
        JsonNode expected = exact.readTree(token);
        JsonNode actual = exact.readTree(mapper.writeValueAsString(value));
        assertEquals(expected.isTextual(), actual.isTextual(), "preserve the JSON token kind");
        if (expected.isNumber()) assertEquals(expected.decimalValue(), actual.decimalValue());
        else assertEquals(expected.textValue(), actual.textValue());
        Object restored = mapper.readValue(mapper.writeValueAsString(value), value.getClass());
        assertEquals(value, restored);
        assertEquals(value.hashCode(), restored.hashCode());
    }

    @ParameterizedTest
    @ValueSource(strings = {"\"12.50\"", "12.50", "42", "12345678901234567890.12345678901234567890"})
    void installedResponsesPreserveAllSevenCostScalars(String token) throws Exception {
        String breakdown = "{\"date\":\"2026-11-27T00:00:00Z\",\"ingest_cost_cents\":" + token
            + ",\"other_cost_cents\":" + token + ",\"query_cost_cents\":" + token
            + ",\"total_cost_cents\":" + token + "}";
        String costEvent = "{\"id\":\"" + ID + "\",\"tenant_id\":\"tenant\",\"workspace_id\":\"" + ID
            + "\",\"actor\":\"synthetic\",\"operation\":\"query\",\"input_tokens\":1,\"output_tokens\":2,"
            + "\"created_at\":\"2026-11-27T00:00:00Z\",\"cost_cents\":" + token + "}";
        String ingest = "{\"id\":\"" + ID + "\",\"tenant_id\":\"tenant\",\"workspace_id\":\"" + ID
            + "\",\"dataset_id\":\"" + ID + "\",\"job_kind\":\"ingest\",\"status\":\"SUCCEEDED\","
            + "\"attempts\":1,\"request_json\":{},\"result_json\":{},\"table_id\":null,\"file_id\":null,"
            + "\"snapshot_id\":null,\"elapsed_ms\":null,\"started_at\":null,\"finished_at\":null,\"cost_cents\":"
            + token + "}";
        var responses = Map.of(
            "/api/v1/billing", "{\"period\":\"day\",\"date_from\":null,\"date_to\":null,\"total_cost_cents\":"
                + token + ",\"breakdown\":[" + breakdown + "]}",
            "/api/v1/cost-events", "{\"items\":[" + costEvent + "],\"total\":1,\"limit\":100,\"offset\":0}",
            "/api/v1/ingest-jobs/" + ID, ingest);
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", exchange -> {
            byte[] body = responses.get(exchange.getRequestURI().getPath()).getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, body.length);
            try (var out = exchange.getResponseBody()) { out.write(body); }
            exchange.close();
        });
        server.start();
        try {
            var client = new ApiClient();
            client.setBasePath("http://127.0.0.1:" + server.getAddress().getPort());
            var mapper = client.getObjectMapper();
            var billing = assertDoesNotThrow(() -> new BillingApi(client)
                .rollup("tenant", "workspace", null, null, null, null).block(TIMEOUT));
            assertNotNull(billing);
            assertEquals(1, billing.getBreakdown().size());
            var row = billing.getBreakdown().getFirst();
            assertScalar(mapper, token, row.getIngestCostCents());
            assertScalar(mapper, token, row.getOtherCostCents());
            assertScalar(mapper, token, row.getQueryCostCents());
            assertScalar(mapper, token, row.getTotalCostCents());
            assertScalar(mapper, token, billing.getTotalCostCents());
            assertNull(billing.getDateFrom());
            assertNull(billing.getDateTo());
            var events = new CostEventsApi(client).listEvents("tenant", "workspace", null, null, null,
                null, null, null, null, null).block(TIMEOUT);
            assertNotNull(events);
            assertEquals(1, events.getItems().size());
            assertScalar(mapper, token, events.getItems().getFirst().getCostCents());
            var job = new IngestJobsApi(client).getJob(ID, "tenant", "workspace", null).block(TIMEOUT);
            assertNotNull(job);
            assertScalar(mapper, token, job.getCostCents());
        } finally {
            server.stop(0);
        }
    }

    @Test
    void nonScalarAndNullCostsAreRejected() {
        ObjectMapper mapper = new ApiClient().getObjectMapper();
        for (String token : List.of("true", "{}", "[]", "null")) {
            for (Class<?> type : List.of(CostCents.class, IngestCostCents.class, OtherCostCents.class,
                    QueryCostCents.class, TotalCostCents.class)) {
                assertThrows(com.fasterxml.jackson.databind.JsonMappingException.class,
                    () -> mapper.readValue(token, type), type.getSimpleName());
            }
        }
        for (var property : Map.of(
                "ingest_cost_cents", BillingBreakdownItem.class, "other_cost_cents", BillingBreakdownItem.class,
                "query_cost_cents", BillingBreakdownItem.class, "total_cost_cents", BillingBreakdownItem.class
                ).entrySet()) {
            assertThrows(com.fasterxml.jackson.databind.JsonMappingException.class,
                () -> mapper.readValue("{\"" + property.getKey() + "\":null}", property.getValue()));
        }
        for (Class<?> type : List.of(CostEventRead.class, IngestJobRead.class)) {
            assertThrows(com.fasterxml.jackson.databind.JsonMappingException.class,
                () -> mapper.readValue("{\"cost_cents\":null}", type));
        }
        assertThrows(com.fasterxml.jackson.databind.JsonMappingException.class,
            () -> mapper.readValue("{\"total_cost_cents\":null}", BillingRollup.class));
    }
}
