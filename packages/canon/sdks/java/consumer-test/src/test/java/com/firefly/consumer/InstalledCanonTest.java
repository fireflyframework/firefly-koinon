package com.firefly.consumer;

import com.firefly.flycanon.sdk.CanonClient;
import com.firefly.flycanon.sdk.AgentScopeDenied;
import com.firefly.flycanon.sdk.model.Models;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.SpringBootConfiguration;
import org.springframework.boot.WebApplicationType;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.util.ClassUtils;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class InstalledCanonTest {
    @SpringBootConfiguration
    @EnableAutoConfiguration
    static class Application { }

    @Test
    void discoversInstalledClientAndPreservesHttpContract() throws Exception {
        var received = new AtomicReference<String>();
        var headers = new AtomicReference<com.sun.net.httpserver.Headers>();
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/api/v1/workspaces", exchange -> {
            received.set(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
            headers.set(exchange.getRequestHeaders());
            byte[] body = """
                    {"id":"ws-1","tenant_id":"acme","name":"Alpha","status":"active",
                     "created_at":"2026-05-22T10:00:00Z","updated_at":"2026-05-22T10:00:00Z"}
                    """.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(201, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        });
        server.createContext("/api/v1/agent/knowledge/denied", exchange -> {
            byte[] body = """
                    {"type":"about:blank","title":"Forbidden","status":403,"code":"agent_scope_denied","detail":"Scope denied"}
                    """.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/problem+json");
            exchange.sendResponseHeaders(403, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        });
        server.createContext("/api/v1/version", exchange -> {
            byte[] body = "{\"service\":\"canon\",\"version\":\"26.10.6\"}".getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        });
        server.createContext("/api/v1/ingest-jobs/job-1/stream", exchange -> {
            byte[] body = "event: completed\ndata: {\"cursor\":7,\"status\":\"done\"}\n\n".getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "text/event-stream");
            exchange.sendResponseHeaders(200, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        });
        server.start();
        try {
            boolean reactive = ClassUtils.isPresent("org.springframework.web.reactive.function.client.WebClient", getClass().getClassLoader());
            assertThat(reactive).isEqualTo(Boolean.parseBoolean(System.getProperty("consumer.reactive")));
            var app = new SpringApplication(Application.class);
            app.setWebApplicationType(WebApplicationType.NONE);
            app.setDefaultProperties(Map.of(
                    "flycanon.base-url", "http://127.0.0.1:" + server.getAddress().getPort(),
                    "flycanon.tenant-id", "acme", "flycanon.workspace-id", "ws-1",
                    "flycanon.agent-token", "test-agent", "flycanon.reactive-auto-configure", reactive));
            try (var context = app.run()) {
                assertThat(context.getBeansOfType(tools.jackson.databind.json.JsonMapper.class)).hasSize(1);
                assertThat(context.getBeansOfType(com.fasterxml.jackson.databind.ObjectMapper.class)).isEmpty();
                CanonClient client = context.getBean(CanonClient.class);
                var result = client.createWorkspace(Models.WorkspaceCreate.of("ws-1", "Alpha"));
                assertWorkspace(result);
                var json = new com.fasterxml.jackson.databind.ObjectMapper().readTree(received.get());
                assertThat(json.path("id").asText()).isEqualTo("ws-1");
                assertThat(json.path("name").asText()).isEqualTo("Alpha");
                assertThat(headers.get().getFirst("X-Tenant-Id")).isEqualTo("acme");
                assertThat(headers.get().getFirst("X-Workspace-Id")).isEqualTo("ws-1");
                assertThat(headers.get().getFirst("X-Agent-Token")).isEqualTo("test-agent");
                assertThatThrownBy(() -> client.agent().getKnowledge("denied")).isInstanceOf(AgentScopeDenied.class);
                if (reactive) {
                    // Reflection keeps the synchronous consumer compilable without optional Reactor classes.
                    Object reactiveClient = context.getBean("reactiveCanonClient");
                    Object mono = reactiveClient.getClass().getMethod("createWorkspace", Models.WorkspaceCreate.class)
                            .invoke(reactiveClient, Models.WorkspaceCreate.of("ws-1", "Alpha"));
                    Object value = Class.forName("reactor.core.publisher.Mono").getMethod("block", Duration.class).invoke(mono, Duration.ofSeconds(5));
                    assertWorkspace((Models.WorkspaceSpec) value);
                    var mapper = new com.fasterxml.jackson.databind.ObjectMapper()
                            .enable(com.fasterxml.jackson.databind.DeserializationFeature.USE_BIG_INTEGER_FOR_INTS);
                    var module = new com.fasterxml.jackson.databind.module.SimpleModule();
                    module.addDeserializer(Models.VersionInfo.class, new com.fasterxml.jackson.databind.JsonDeserializer<>() {
                        @Override
                        public Models.VersionInfo deserialize(com.fasterxml.jackson.core.JsonParser parser,
                                com.fasterxml.jackson.databind.DeserializationContext ctxt) throws java.io.IOException {
                            com.fasterxml.jackson.databind.JsonNode jsonValue = parser.readValueAsTree();
                            return new Models.VersionInfo(jsonValue.path("service").asText(),
                                    "custom-" + jsonValue.path("version").asText(), null, null, null, null, null);
                        }
                    });
                    mapper.registerModule(module);
                    Class<?> clientType = reactiveClient.getClass();
                    Object builder = clientType.getMethod("builder").invoke(null);
                    builder.getClass().getMethod("baseUrl", String.class)
                            .invoke(builder, "http://127.0.0.1:" + server.getAddress().getPort());
                    builder.getClass().getMethod("objectMapper", com.fasterxml.jackson.databind.ObjectMapper.class)
                            .invoke(builder, mapper);
                    Object custom = builder.getClass().getMethod("build").invoke(builder);
                    Object customVersion = clientType.getMethod("version").invoke(custom);
                    var version = (Models.VersionInfo) Class.forName("reactor.core.publisher.Mono")
                            .getMethod("block", Duration.class).invoke(customVersion, Duration.ofSeconds(5));
                    assertThat(version.version()).isEqualTo("custom-26.10.6");
                    Object stream = clientType.getMethod("streamJob", String.class, long.class).invoke(custom, "job-1", 0L);
                    Object collected = Class.forName("reactor.core.publisher.Flux").getMethod("collectList").invoke(stream);
                    var frames = (java.util.List<?>) Class.forName("reactor.core.publisher.Mono")
                            .getMethod("block", Duration.class).invoke(collected, Duration.ofSeconds(5));
                    assertThat(frames).hasSize(1);
                    var frame = (Models.StreamFrame) frames.getFirst();
                    assertThat(frame.event()).isEqualTo("completed");
                    assertThat(frame.cursor()).isEqualTo(7L);
                    assertThat(frame.data().get("cursor")).isEqualTo(java.math.BigInteger.valueOf(7));
                } else {
                    assertThat(context.containsBean("reactiveCanonClient")).isFalse();
                    assertThat(ClassUtils.isPresent("reactor.core.publisher.Mono", getClass().getClassLoader())).isFalse();
                    assertThat(ClassUtils.isPresent("io.netty.channel.Channel", getClass().getClassLoader())).isFalse();
                }
            }
        } finally {
            server.stop(0);
        }
    }

    private static void assertWorkspace(Models.WorkspaceSpec result) {
        assertThat(result.id()).isEqualTo("ws-1");
        assertThat(result.tenantId()).isEqualTo("acme");
        assertThat(result.createdAt()).isEqualTo(OffsetDateTime.parse("2026-05-22T10:00:00Z"));
    }
}
