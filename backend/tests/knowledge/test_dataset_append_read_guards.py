# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Retained dataset reads require their own qualified admission policy."""

import pytest
from test_legacy_read import admission


@pytest.mark.parametrize("path", ["/datasets", "/datasets/dataset", "/tables/table", "/queries/query"])
def test_retained_dataset_read_requires_a_qualified_policy(path):
    _, policies = admission(None)
    assert policies.resolve("GET", "/api/v1/structured" + path) is None
