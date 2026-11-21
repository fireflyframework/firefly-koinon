# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Storage-independent fingerprints for a governed search generation."""

import pytest

from flycanon.core.projection_manifest import projection_manifest_sha256


def record(key="document", **changes):
    return {
        "id": key,
        "text": "Revenue",
        "metadata": {"year": 2026, "approved": True},
        "embedding": [0.1, -0.0],
        **changes,
    }


def test_readback_normalizes_vector_precision_metadata_order_and_zero():
    original = record()
    restored = record(metadata={"approved": True, "year": 2026}, embedding=[0.10000000149011612, 0.0])
    assert projection_manifest_sha256([original]) == projection_manifest_sha256([restored])


def test_v1_wire_fingerprint_stays_compatible_across_workers_and_releases():
    single = record("a", text="b", metadata={}, embedding=[1])
    assert (
        projection_manifest_sha256([single])
        == "a69f2cdf45e3a0fd28af292dbe0d9196243d2cbdecaeb829e5956e711e764bd7"
    )


def test_membership_order_and_content_are_part_of_the_manifest():
    a, b = record(), record("appendix")
    variations = [
        [],
        [a],
        [a, b],
        [b, a],
        [record(text="Cost")],
        [record(metadata={})],
        [record(embedding=[0.2, 0])],
        [b],
    ]
    assert len({projection_manifest_sha256(v) for v in variations}) == len(variations)


@pytest.mark.parametrize(
    "invalid",
    [
        [record(), record()],
        [record(embedding=[])],
        [record(embedding=[False])],
        [record(embedding=[float("inf")])],
        [record(embedding=[1e40])],
        [record(), record("b", embedding=[0.5])],
        [record(metadata={"_namespace": "other"})],
        [record(metadata={"_koinon_generation": "other"})],
        [record(metadata={"a": []})],
        [record(metadata={"a": float("nan")})],
        [record(id="")],
        [record(extra=True)],
    ],
)
def test_rejects_unrepresentable_or_ambiguous_records(invalid):
    with pytest.raises(ValueError):
        projection_manifest_sha256(invalid)
