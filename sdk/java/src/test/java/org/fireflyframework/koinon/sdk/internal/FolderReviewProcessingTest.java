// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
package org.fireflyframework.koinon.sdk.internal;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;

import java.util.Arrays;
import org.fireflyframework.koinon.sdk.model.FolderReviewPage;
import org.junit.jupiter.api.Test;

final class FolderReviewProcessingTest {
  private final JsonCodec codec = new JsonCodec();

  @Test
  void folderReviewKeepsOlderConstructorAndDecodesMissingRoles() throws Exception {
    var olderSignature = Arrays.stream(FolderReviewPage.class.getRecordComponents())
        .filter(component -> !component.getName().equals("missingProcessingRoles"))
        .map(component -> component.getType()).toArray(Class<?>[]::new);
    assertNotNull(FolderReviewPage.class.getConstructor(olderSignature));
    var older = codec.mapper.readValue("{}", FolderReviewPage.class);
    assertEquals(codec.mapper.createArrayNode(), codec.tree(codec.encode(older)).path("missing_processing_roles"));

    var review = codec.mapper.readValue(
        "{\"missing_processing_roles\":[\"structured.embedding\"]}", FolderReviewPage.class);
    assertEquals("structured.embedding",
        codec.tree(codec.encode(review)).path("missing_processing_roles").path(0).asText());
  }
}
