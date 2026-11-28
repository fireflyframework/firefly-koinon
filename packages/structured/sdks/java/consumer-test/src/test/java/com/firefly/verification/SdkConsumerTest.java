package com.firefly.verification;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.core.JsonGenerator;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.JsonSerializer;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializerProvider;
import com.fasterxml.jackson.databind.module.SimpleModule;
import com.firefly.flyquery.ApiClient;
import com.firefly.flyquery.api.WorkspacesApi;
import com.firefly.flyquery.model.WorkspaceCreate;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.springframework.boot.SpringBootConfiguration;
import org.springframework.boot.WebApplicationType;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.http.MediaType;
import org.springframework.web.reactive.function.client.WebClientResponseException;

/** Exercises the installed SDK, without importing its source or adding its transitive dependencies. */
class SdkConsumerTest {
    @SpringBootConfiguration
    @EnableAutoConfiguration
    static class Application {}

    @Test
    void generatedResourcePreservesNullableJsonDatesAndHeadersInBootApplication() throws Exception {
        var body = new AtomicReference<String>();
        var tenant = new AtomicReference<String>();
        var correlation = new AtomicReference<String>();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/api/v1/workspaces", exchange -> {
            body.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            tenant.set(exchange.getRequestHeaders().getFirst("X-Tenant-Id"));
            correlation.set(exchange.getRequestHeaders().getFirst("X-Correlation-Id"));
            byte[] response = ("{\"id\":\"12345678-1234-1234-1234-123456789abc\","
                + "\"name\":\"Finanzas\",\"created_at\":\"2026-11-19T12:34:56Z\","
                + "\"kms_key_uri\":null,\"future_field\":true}").getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(201, response.length);
            try (var output = exchange.getResponseBody()) { output.write(response); }
        });
        server.start();
        try (var context = new SpringApplicationBuilder(Application.class)
                .web(WebApplicationType.NONE).properties("spring.main.banner-mode=off").run()) {
            // Boot's Jackson 3 mapper must coexist with the SDK's Jackson 2 model modules.
            assertNotNull(context.getBean(tools.jackson.databind.json.JsonMapper.class));
            ApiClient client = new ApiClient();
            client.setBasePath("http://127.0.0.1:" + server.getAddress().getPort());
            UUID requestId = UUID.fromString("87654321-4321-4321-4321-cba987654321");
            var result = new WorkspacesApi(client).create("tenant-a", "workspace-a",
                new WorkspaceCreate().name("Finanzas").slug("finance").kmsKeyUri(null),
                requestId, "create-finance").block(Duration.ofSeconds(10));
            assertNotNull(result);
            assertEquals(UUID.fromString("12345678-1234-1234-1234-123456789abc"), result.getId());
            assertEquals(OffsetDateTime.parse("2026-11-19T12:34:56Z"), result.getCreatedAt());
            assertEquals("Finanzas", result.getName());
            assertNull(result.getKmsKeyUri());
            JsonNode sent = new ObjectMapper().readTree(body.get());
            assertEquals("Finanzas", sent.get("name").asText());
            assertTrue(sent.has("kms_key_uri"));
            assertTrue(sent.get("kms_key_uri").isNull());
            assertFalse(sent.has("retention_days"), "undefined must remain absent, not a wrapper object");
            assertEquals("tenant-a", tenant.get());
            assertEquals(requestId.toString(), correlation.get());
        } finally {
            server.stop(0);
        }
    }

    record CustomPayload(String value) {}

    @Test
    void suppliedJacksonMapperControlsWireEncodingAndHttpErrorsRemainVisible() throws Exception {
        var body = new AtomicReference<String>();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/denied", exchange -> {
            body.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            byte[] response = "{\"detail\":\"denied\"}".getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(403, response.length);
            try (var output = exchange.getResponseBody()) { output.write(response); }
        });
        server.start();
        try {
            ObjectMapper mapper = ApiClient.createDefaultMapper(null);
            SimpleModule module = new SimpleModule();
            module.addSerializer(CustomPayload.class, new JsonSerializer<CustomPayload>() {
                @Override
                public void serialize(CustomPayload payload, JsonGenerator generator,
                        SerializerProvider provider) throws IOException {
                    generator.writeStartObject();
                    generator.writeStringField("custom_value", payload.value());
                    generator.writeEndObject();
                }
            });
            mapper.registerModule(module);
            var client = ApiClient.buildWebClient(mapper);
            var error = assertThrows(WebClientResponseException.Forbidden.class, () -> client.post()
                .uri("http://127.0.0.1:" + server.getAddress().getPort() + "/denied")
                .contentType(MediaType.APPLICATION_JSON).bodyValue(new CustomPayload("checked"))
                .retrieve().bodyToMono(String.class).block(Duration.ofSeconds(10)));
            assertEquals("{\"detail\":\"denied\"}", error.getResponseBodyAsString());
            assertEquals("{\"custom_value\":\"checked\"}", body.get());
        } finally {
            server.stop(0);
        }
    }
}
