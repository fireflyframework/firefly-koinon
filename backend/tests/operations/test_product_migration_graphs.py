# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Product migration extensions preserve standalone history identities."""

import importlib.util
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory


def test_document_product_extension_preserves_standalone_head():
    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location("product_migrate", root / "deploy/migrate.py")
    assert spec is not None and spec.loader is not None
    deploy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(deploy)
    versions = root / "packages/canon/migrations/versions"
    standalone = Config()
    standalone.set_main_option("script_location", str(versions.parent))
    standalone.set_main_option("version_locations", str(versions))
    standalone.set_main_option("path_separator", "os")
    assert ScriptDirectory.from_config(standalone).get_heads() == ["0017_embedding_sets"]
    product = ScriptDirectory.from_config(deploy.history_config("canon", versions, None))
    assert product.get_heads() == ["0037_folder_generations"]
    assert product.get_revision("0037_folder_generations").down_revision == "0036_adoption_document_epoch"
    assert product.get_revision("0036_adoption_document_epoch").down_revision == "0035_recorded_part_fence"
    assert product.get_revision("0035_recorded_part_fence").down_revision == "0034_recorded_predicates"
    assert product.get_revision("0034_recorded_predicates").down_revision == "0033_deleted_projection"
    assert product.get_revision("0033_deleted_projection").down_revision == "0032_projection_retirement"
    assert product.get_revision("0032_projection_retirement").down_revision == "0031_projection_recovery"
    assert product.get_revision("0031_projection_recovery").down_revision == "0030_projection_ack"
    assert product.get_revision("0030_projection_ack").down_revision == "0029_projection_journal"
    assert product.get_revision("0029_projection_journal").down_revision == "0028_vector_publication"
    assert product.get_revision("0028_vector_publication").down_revision == "0027_writer_policy_cutover"
    assert product.get_revision("0027_writer_policy_cutover").down_revision == "0026_source_lookup_index"
    assert (
        product.get_revision("0026_source_lookup_index").down_revision == "0025_source_writer_participation"
    )
    assert (
        product.get_revision("0025_source_writer_participation").down_revision == "0024_source_head_revisions"
    )
    assert (
        product.get_revision("0024_source_head_revisions").down_revision == "0023_source_publication_baseline"
    )
    assert product.get_revision("0018_index_provisioning").down_revision == "0017_embedding_sets"
    assert product.get_revision("0019_curated_knowledge").down_revision == "0018_index_provisioning"
    assert product.get_revision("0020_source_lineage").down_revision == "0019_curated_knowledge"
    assert product.get_revision("0021_pinned_originals").down_revision == "0020_source_lineage"
    assert product.get_revision("0022_readiness_generations").down_revision == "0021_pinned_originals"
    assert (
        product.get_revision("0023_source_publication_baseline").down_revision == "0022_readiness_generations"
    )


def test_structured_product_extension_preserves_standalone_head():
    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location("product_migrate", root / "deploy/migrate.py")
    assert spec is not None and spec.loader is not None
    deploy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(deploy)
    versions = root / "packages/structured/migrations/versions"
    standalone = Config()
    standalone.set_main_option("script_location", str(versions.parent))
    standalone.set_main_option("version_locations", str(versions))
    standalone.set_main_option("path_separator", "os")
    assert ScriptDirectory.from_config(standalone).get_heads() == ["0016_live_table_names"]
    product = ScriptDirectory.from_config(deploy.history_config("structured", versions, None))
    assert product.get_heads() == ["0034_workspace_query_access"]
    assert (
        product.get_revision("0034_workspace_query_access").down_revision == "0033_metadata_command_results"
    )
    assert (
        product.get_revision("0033_metadata_command_results").down_revision
        == "0032_metadata_authoring_commands"
    )
    assert product.get_revision("0032_metadata_authoring_commands").down_revision == "0031_folder_generations"
    assert product.get_revision("0031_folder_generations").down_revision == "0030_workbook_adoption"
    assert product.get_revision("0030_workbook_adoption").down_revision == "0029_writer_policy_cutover"
    primary = ScriptDirectory.from_config(
        deploy.history_config("native", root / "deploy/migrations/native_versions", None)
    )
    assert primary.get_heads() == ["koinon_0102_chat_integrity"]
    assert (
        primary.get_revision("koinon_0102_chat_integrity").down_revision
        == "koinon_0101_native_proof_scope"
    )
    assert primary.get_revision("koinon_0101_native_proof_scope").down_revision == "koinon_0100_feed_indexes"
    assert primary.get_revision("koinon_0100_feed_indexes").down_revision == "koinon_0099_folder_heartbeat"
    assert primary.get_revision("koinon_0099_folder_heartbeat").down_revision == "koinon_0098_provider_feed"
    assert primary.get_revision("koinon_0098_provider_feed").down_revision == "koinon_0097_intake_capacity"
    assert (
        primary.get_revision("koinon_0097_intake_capacity").down_revision == "koinon_0096_folder_generations"
    )
    assert (
        primary.get_revision("koinon_0096_folder_generations").down_revision == "koinon_0095_start_recovery"
    )
    assert primary.get_revision("koinon_0095_start_recovery").down_revision == "koinon_0094_paused_operation"
    operation = primary.get_revision("koinon_0094_paused_operation")
    assert operation.down_revision == "koinon_0093_first_replacement"
    replacement = primary.get_revision("koinon_0093_first_replacement")
    assert replacement.down_revision == "koinon_0092_workbook_placement"
    placement = primary.get_revision("koinon_0092_workbook_placement")
    assert placement.down_revision == "koinon_0091_paused_verification"
    paused = primary.get_revision("koinon_0091_paused_verification")
    assert paused.down_revision == "koinon_0090_workbook_adoption"
    assert (
        primary.get_revision("koinon_0090_workbook_adoption").down_revision == "koinon_0089_embedding_history"
    )
    assert product.get_revision("0029_writer_policy_cutover").down_revision == "0028_dataset_writer_guards"
    assert (
        product.get_revision("0028_dataset_writer_guards").down_revision == "0027_dataset_membership_revision"
    )
    assert product.get_revision("0027_dataset_membership_revision").down_revision == "0026_live_table_names"
    assert product.get_revision("0026_live_table_names").down_revision == (
        "0025_source_publication_baseline",
        "0016_live_table_names",
    )
    assert product.get_revision("0016_live_table_names").down_revision == "0015_versioned_embedding_sets"
    assert (
        product.get_revision("0025_source_publication_baseline").down_revision
        == "0024_replacement_member_locators"
    )
    assert product.get_revision("0020_bulk_query_operations").down_revision == "0019_consumer_context"
    assert product.get_revision("0019_consumer_context").down_revision == "0018_bulk_operations"
    assert product.get_revision("0018_bulk_operations").down_revision == "0017_snapshot_coordinates"
    assert product.get_revision("0017_snapshot_coordinates").down_revision == "0016_immutable_file_lineage"
    assert (
        product.get_revision("0016_immutable_file_lineage").down_revision == "0015_versioned_embedding_sets"
    )
