// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package com.firefly.verification;

import static org.junit.jupiter.api.Assertions.*;

import com.firefly.flyquery.ApiClient;
import com.firefly.flyquery.api.AgentVersionApi;
import com.firefly.flyquery.api.VersionApi;
import com.firefly.flyquery.api.WorkspacesApi;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Supplier;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.ResponseEntity;
import org.springframework.web.reactive.function.client.WebClient.ResponseSpec;
import org.springframework.web.reactive.function.client.WebClientResponseException;
import reactor.core.publisher.Mono;

/** Public calls compiled against the installed artifact and exercised over HTTP. */
class JsonResponseConsumerTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(5);
    private static final UUID CORRELATION = new UUID(0, 3);
    private static final String WORKSPACE = new UUID(0, 2).toString();
    private static final String TOKEN = "synthetic-agent-token-for-local-test";

    @ParameterizedTest
    @ValueSource(strings = {"version", "agent", "purge"})
    void jsonAccessorsPreserveVoidContractsAndHttpMetadata(String operation) throws Exception {
        boolean purge = operation.equals("purge");
        String path = purge ? "/api/v1/workspaces/" + WORKSPACE + ":purge"
            : operation.equals("agent") ? "/api/v1/agent/version" : "/api/v1/version";
        int expectedStatus = purge ? 202 : 200;
        var responseStatus = new AtomicInteger(expectedStatus);
        String json = (purge ? "{\"status\":\"accepted\",\"tombstone_expires_at\":\"+30d\","
            : "{\"name\":\"flyquery\",\"version\":\"26.11.4\",")
            + "\"extra\":{\"ready\":true,\"values\":[1,null]}}";
        List<List<String>> requests = Collections.synchronizedList(new ArrayList<>());
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", exchange -> {
            var headers = exchange.getRequestHeaders();
            requests.add(java.util.Arrays.asList(exchange.getRequestMethod(),
                exchange.getRequestURI().toString(), headers.getFirst("X-Tenant-Id"),
                headers.getFirst("X-Workspace-Id"), headers.getFirst("X-Agent-Token"),
                headers.getFirst("X-Correlation-Id"), headers.getFirst("Idempotency-Key")));
            byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.getResponseHeaders().set("X-Result", "preserved");
            exchange.sendResponseHeaders(responseStatus.get(), bytes.length);
            try (var output = exchange.getResponseBody()) { output.write(bytes); }
            exchange.close();
        });
        server.start();
        try {
            ApiClient client = new ApiClient();
            client.setBasePath("http://127.0.0.1:" + server.getAddress().getPort());
            Supplier<Mono<Void>> legacy;
            Supplier<Mono<ResponseEntity<Void>>> legacyInfo;
            Supplier<ResponseSpec> legacyRaw;
            Supplier<Mono<Map<String, Object>>> read;
            Supplier<Mono<ResponseEntity<Map<String, Object>>>> readInfo;
            Supplier<ResponseSpec> readRaw;
            Class<?> apiType;
            Class<?>[] parameters;
            String name;
            if (purge) {
                var api = new WorkspacesApi(client);
                legacy = () -> api.purge(WORKSPACE, "tenant", "workspace", CORRELATION, "synthetic-purge-key");
                legacyInfo = () -> api.purgeWithHttpInfo(WORKSPACE, "tenant", "workspace", CORRELATION, "synthetic-purge-key");
                legacyRaw = () -> api.purgeWithResponseSpec(WORKSPACE, "tenant", "workspace", CORRELATION, "synthetic-purge-key");
                read = () -> api.purgeAccepted(WORKSPACE, "tenant", "workspace", CORRELATION, "synthetic-purge-key");
                readInfo = () -> api.purgeAcceptedWithHttpInfo(WORKSPACE, "tenant", "workspace", CORRELATION, "synthetic-purge-key");
                readRaw = () -> api.purgeAcceptedWithResponseSpec(WORKSPACE, "tenant", "workspace", CORRELATION, "synthetic-purge-key");
                apiType = WorkspacesApi.class;
                parameters = new Class<?>[] {String.class, String.class, String.class, UUID.class, String.class};
                name = "purge";
            } else if (operation.equals("agent")) {
                var api = new AgentVersionApi(client);
                legacy = () -> api.version(TOKEN, CORRELATION);
                legacyInfo = () -> api.versionWithHttpInfo(TOKEN, CORRELATION);
                legacyRaw = () -> api.versionWithResponseSpec(TOKEN, CORRELATION);
                read = () -> api.versionRead(TOKEN, CORRELATION);
                readInfo = () -> api.versionReadWithHttpInfo(TOKEN, CORRELATION);
                readRaw = () -> api.versionReadWithResponseSpec(TOKEN, CORRELATION);
                apiType = AgentVersionApi.class;
                parameters = new Class<?>[] {String.class, UUID.class};
                name = "version";
            } else {
                var api = new VersionApi(client);
                legacy = () -> api.version("tenant", "workspace", CORRELATION);
                legacyInfo = () -> api.versionWithHttpInfo("tenant", "workspace", CORRELATION);
                legacyRaw = () -> api.versionWithResponseSpec("tenant", "workspace", CORRELATION);
                read = () -> api.versionRead("tenant", "workspace", CORRELATION);
                readInfo = () -> api.versionReadWithHttpInfo("tenant", "workspace", CORRELATION);
                readRaw = () -> api.versionReadWithResponseSpec("tenant", "workspace", CORRELATION);
                apiType = VersionApi.class;
                parameters = new Class<?>[] {String.class, String.class, UUID.class};
                name = "version";
            }
            // Pin both erased linkage descriptors and the original generic return contracts.
            assertEquals(Mono.class, apiType.getMethod(name, parameters).getReturnType());
            assertEquals("reactor.core.publisher.Mono<java.lang.Void>",
                apiType.getMethod(name, parameters).getGenericReturnType().getTypeName());
            assertEquals("reactor.core.publisher.Mono<org.springframework.http.ResponseEntity<java.lang.Void>>",
                apiType.getMethod(name + "WithHttpInfo", parameters).getGenericReturnType().getTypeName());
            assertEquals(ResponseSpec.class, apiType.getMethod(name + "WithResponseSpec", parameters).getReturnType());
            assertNull(legacy.get().block(TIMEOUT));
            var oldInfo = legacyInfo.get().block(TIMEOUT);
            assertNotNull(oldInfo);
            assertNull(oldInfo.getBody());
            assertEquals(expectedStatus, oldInfo.getStatusCode().value());
            assertEquals("preserved", oldInfo.getHeaders().getFirst("X-Result"));
            var expected = client.getObjectMapper().readTree(json);
            assertEquals(expected, client.getObjectMapper().valueToTree(read.get().block(TIMEOUT)));
            var info = readInfo.get().block(TIMEOUT);
            assertNotNull(info);
            assertEquals(expected, client.getObjectMapper().valueToTree(info.getBody()));
            assertEquals(expectedStatus, info.getStatusCode().value());
            assertEquals("preserved", info.getHeaders().getFirst("X-Result"));
            for (var raw : List.of(legacyRaw, readRaw)) {
                var response = raw.get().toEntity(new ParameterizedTypeReference<Map<String, Object>>() {}).block(TIMEOUT);
                assertNotNull(response);
                assertEquals(expected, client.getObjectMapper().valueToTree(response.getBody()));
                assertEquals(expectedStatus, response.getStatusCode().value());
                assertEquals("preserved", response.getHeaders().getFirst("X-Result"));
            }
            assertEquals(6, requests.size());
            for (var request : requests) {
                assertEquals(purge ? "DELETE" : "GET", request.get(0));
                assertEquals(path, request.get(1));
                if (operation.equals("agent")) {
                    assertEquals(TOKEN, request.get(4));
                } else {
                    assertEquals("tenant", request.get(2));
                    assertEquals("workspace", request.get(3));
                }
                assertEquals(CORRELATION.toString(), request.get(5));
                if (purge) assertEquals("synthetic-purge-key", request.get(6));
            }
            responseStatus.set(403);
            for (Supplier<? extends Mono<?>> call : List.<Supplier<? extends Mono<?>>>of(legacy, legacyInfo, read, readInfo)) {
                var error = assertThrows(WebClientResponseException.Forbidden.class, () -> call.get().block(TIMEOUT));
                assertEquals(json, error.getResponseBodyAsString());
                assertEquals("preserved", error.getHeaders().getFirst("X-Result"));
            }
        } finally {
            server.stop(0);
        }
    }
}
