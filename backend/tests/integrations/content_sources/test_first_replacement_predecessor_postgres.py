# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Storage boundary for the first changed file after accepting a folder upgrade."""

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb
from test_adopted_folder_outcomes_postgres import prepare_replacement, reserve_replacement
from test_adopted_folder_outcomes_postgres import published_folder_placement as published_folder_placement
from test_folder_adoption_schema_postgres import retained_pdf as retained_pdf
from test_folder_adoption_schema_postgres import seed_historical_folder_kind as seed_historical_folder_kind
from test_folder_adoption_schema_postgres import source_database as source_database
from test_folder_adoption_schema_postgres import source_sessions as source_sessions
from test_folder_adoption_schema_postgres import upgrade_and_resume, verify
from test_source_migration_postgres import load

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("retained_pdf", ["Report.pdf", "Workbook.xlsx"], indirect=True)
async def test_first_changed_file_requires_both_apply_proof_and_consumed_live_effect(
    retained_pdf, source_database
):
    _, uri, _, name = retained_pdf
    _, publisher, _ = source_database
    with psycopg.connect(uri) as db:
        upgrade_and_resume(db)
        revision = db.execute(
            "SELECT published_local_revision FROM koinon_content_objects WHERE id='origin'"
        ).fetchone()[0]
        prepare_replacement(db, revision, dataset=name == "Workbook.xlsx")
        grants = load("deploy/provision_roles.py")
        for relation in (
            "koinon_content_imports",
            "koinon_content_imported_assets",
            "koinon_content_file_processing_resolutions",
            "lattice_audit",
        ):
            grants.grant_table(db, relation, publisher)
        db.commit()
        effect = dict(
            action="replace",
            policy_id="updated-policy",
            resolution_id="replace-resolution",
            observation_id="replace-observation",
            remote_version="v2",
            work_id="replace-work",
        )

        def consume(candidate, *, digest="e" * 64, lifetime=60):
            # Stage the private verifier result as the fixture owner to isolate the import trigger.
            db.execute(
                "INSERT INTO koinon_adoption.consumptions VALUES (%s,%s,%s,8,"
                "clock_timestamp()+make_interval(secs=>%s))",
                ("current", Jsonb(candidate), digest, lifetime),
            )

        for case in (
            "missing consumption",
            "wrong bytes",
            "expired",
            "wrong observation",
            "changed native proof",
            "exact",
            "exact retry",
        ):
            with db.transaction(force_rollback=True):
                verify(
                    db,
                    "current",
                    run_id="updated-run",
                    completeness_sha256=("1" if case == "changed native proof" else "9") * 64,
                )
                if case != "missing consumption":
                    consume(
                        {**effect, "observation_id": "updated-observation"}
                        if case == "wrong observation"
                        else effect,
                        digest=("c" if case == "wrong bytes" else "e") * 64,
                        lifetime=-1 if case == "expired" else 60,
                    )
                db.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(publisher)))
                if case.startswith("exact"):
                    reserve_replacement(db)
                    db.execute("RESET ROLE")
                    assert db.execute(
                        "SELECT prior_attempt_id,effective_revision,verification_id,"
                        "upgrade_verification_id,adoption_id "
                        "FROM koinon_adoption.replacement_predecessors WHERE attempt_id=%s",
                        ("replacement-attempt",),
                    ).fetchone() == ("attempt", revision, "current", "apply-witness", None)
                else:
                    with (
                        pytest.raises(psycopg.errors.CheckViolation, match="requires adoption"),
                        db.transaction(),
                    ):
                        reserve_replacement(db)
        assert db.execute("SELECT count(*) FROM koinon_adoption.publications").fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM koinon_adoption.replacement_predecessors").fetchone() == (0,)
