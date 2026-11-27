# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Complete producer inputs and replay identity remain detached from mutable inputs."""

from uuid import UUID

import pytest

from flyquery.core.services.metadata_provenance import (
    MetadataAuthoring,
    MetadataManifest,
    MetadataMutation,
    MetadataProvenanceInvalid,
    TableSnapshot,
)


def identifier(value):
    return UUID(int=value)


def test_manifest_retains_all_inputs_and_rejects_conflicting_table_versions():
    first = TableSnapshot(identifier(1), identifier(2), identifier(3))
    other = TableSnapshot(identifier(1), identifier(4), identifier(5))
    parent = MetadataManifest((other,), query_ids=(identifier(6),))
    manifest = MetadataManifest.combine((first,), ((identifier(7), parent),))
    assert manifest.document() == {
        "schema": "koinon.structured-metadata-provenance.v1",
        "complete": True,
        "tables": [first.document(), other.document()],
        "provenance_ids": [str(identifier(7))],
        "query_ids": [str(identifier(6))],
    }
    with pytest.raises(MetadataProvenanceInvalid, match="snapshot"):
        MetadataManifest.combine(
            (TableSnapshot(identifier(1), identifier(4), identifier(8)),), ((identifier(7), parent),)
        )


def test_manifest_is_detached_bounded_and_requires_exact_complete_shape():
    document = MetadataManifest((TableSnapshot(identifier(1), identifier(2), identifier(3)),)).document()
    manifest = MetadataManifest.parse(document)
    document["tables"].clear()
    assert len(manifest.tables) == 1
    for malformed in (
        {**manifest.document(), "complete": False},
        {**manifest.document(), "unknown": True},
        {**manifest.document(), "tables": [{"table_id": str(identifier(2))}]},
    ):
        with pytest.raises(MetadataProvenanceInvalid):
            MetadataManifest.parse(malformed)
    with pytest.raises(MetadataProvenanceInvalid, match="500"):
        MetadataManifest(
            tuple(TableSnapshot(identifier(1), identifier(n + 2), identifier(n + 1002)) for n in range(501))
        )


def test_request_identity_includes_scope_actor_action_prior_revision_and_exact_inputs():
    changes = {"definition": "Revenue", "tags_json": ["finance"]}
    authoring = MetadataAuthoring(
        tenant="north",
        workspace=identifier(1),
        actor="issuer|author",
        producer="manual",
        operation=identifier(2),
        members=(
            MetadataMutation(
                kind="glossary",
                action="update",
                target=identifier(3),
                prior_provenance=identifier(4),
                prior_revision="2026-11-27T00:00:00+00:00",
                changes=changes,
            ),
        ),
        manifest=MetadataManifest(provenance_ids=(identifier(4),)),
    )
    original = authoring.request_document()
    changes["tags_json"].append("mutated")
    returned = authoring.request_document()
    returned["members"][0]["changes"]["tags_json"].clear()
    assert authoring.request_document() == original
    assert original["actor"] == "issuer|author"
    assert original["tenant"] == "north"
    assert original["workspace"] == str(identifier(1))
    member = original["members"][0]
    assert member["kind"] == "glossary"
    assert member["action"] == "update"
    assert member["target"] == str(identifier(3))
    assert member["prior_provenance"] == str(identifier(4))
    assert member["prior_revision"] == "2026-11-27T00:00:00+00:00"
    assert original["manifest"] == MetadataManifest(provenance_ids=(identifier(4),)).document()
    assert authoring.entity_id(0) == identifier(3)
    assert authoring.provenance_id(0) != authoring.entity_id(0)
    with pytest.raises(MetadataProvenanceInvalid):
        authoring.entity_id(500)


@pytest.mark.parametrize(
    "action,target,prior,revision",
    [
        ("create", identifier(3), None, None),
        ("create", None, identifier(4), None),
        ("create", None, None, "revision"),
        ("update", None, identifier(4), "revision"),
        ("update", identifier(3), None, "revision"),
        ("delete", identifier(3), identifier(4), None),
    ],
)
def test_mutation_preconditions_are_explicit(action, target, prior, revision):
    with pytest.raises(MetadataProvenanceInvalid):
        MetadataMutation("glossary", action, target, prior, revision, {})


def test_ordered_group_identity_binds_every_kind_and_member():
    from dataclasses import replace

    first = MetadataMutation("glossary", "create", None, None, None, {"term": "Sales"})
    second = MetadataMutation("metric", "create", None, None, None, {"name": "Revenue"})
    authoring = MetadataAuthoring(
        "north", identifier(1), "issuer|author", "manual", identifier(2), (first, second), MetadataManifest()
    )
    replay = replace(authoring)
    changed = replace(authoring, members=(second, first))
    assert replay.entity_id(0) == authoring.entity_id(0)
    assert authoring.entity_id(0) != changed.entity_id(0)
    assert authoring.entity_id(0) != authoring.entity_id(1)
    assert authoring.request_document() != changed.request_document()
