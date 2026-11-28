package com.firefly.flycanon.sdk;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationContext;
import com.fasterxml.jackson.databind.JsonDeserializer;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.module.SimpleModule;
import com.firefly.flycanon.sdk.model.Models;
import com.github.tomakehurst.wiremock.WireMockServer;
import org.junit.jupiter.api.Test;

import java.io.IOException;

import static com.github.tomakehurst.wiremock.client.WireMock.*;
import static com.github.tomakehurst.wiremock.core.WireMockConfiguration.options;
import static org.assertj.core.api.Assertions.assertThat;

class CanonClientMapperTest {
    @Test
    void usesSuppliedJackson2MapperToDecodeResponses() {
        var server = new WireMockServer(options().dynamicPort());
        server.start();
        try {
            server.stubFor(get(urlEqualTo("/api/v1/version"))
                    .willReturn(okJson("{\"service\":\"canon\",\"version\":\"26.10.6\"}")));
            var module = new SimpleModule().addDeserializer(Models.VersionInfo.class,
                    new JsonDeserializer<Models.VersionInfo>() {
                        @Override
                        public Models.VersionInfo deserialize(JsonParser parser, DeserializationContext context) throws IOException {
                            com.fasterxml.jackson.databind.JsonNode value = parser.readValueAsTree();
                            return new Models.VersionInfo("custom-" + value.path("service").asText(),
                                    "custom-version", null, null, null, null, null);
                        }
                    });
            var client = CanonClient.builder().baseUrl(server.baseUrl())
                    .objectMapper(new ObjectMapper().registerModule(module)).build();
            assertThat(client.version().version()).isEqualTo("custom-version");
        } finally {
            server.stop();
        }
    }
}
