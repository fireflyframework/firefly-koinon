# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0

import psycopg
import pytest
from test_folder_adoption_schema_postgres import (
    retained_pdf as retained_pdf,
)
from test_folder_adoption_schema_postgres import (
    seed_historical_folder_kind as seed_historical_folder_kind,
)
from test_folder_adoption_schema_postgres import (
    source_database as source_database,
)
from test_folder_adoption_schema_postgres import (
    source_sessions as source_sessions,
)
from test_folder_adoption_schema_postgres import (
    upgrade_and_resume,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_candidate_requires_actual_active_run_and_preserves_producer(retained_pdf):
    _, uri, _, _ = retained_pdf
    with psycopg.connect(uri) as db:
        upgrade_and_resume(db)
        db.execute(
            "INSERT INTO lattice_memberships(id,subject,tenant_id,workspace_id,role,active,created_at) "
            "VALUES('writer','issuer|alice','retained','workspace','editor',true,now())"
        )
        arguments = ("retained", "updated-run", "updated-work", "updated-observation", "structure-worker", 1)
        query = "SELECT koinon_adoption.verifier_candidate(%s,%s,%s,%s,%s,%s)"
        candidate = db.execute(query, arguments).fetchone()[0]
        assert candidate["producer"]["attempt_id"] == "attempt"
        assert candidate["producer"]["native_domain"] == "canon"
        assert candidate["action"] == "settle"
        assert candidate["remote_version"] == candidate["producer"]["remote_version"]
        for index, other in (
            (0, "other-tenant"),
            (2, "wrong-work"),
            (3, "wrong-observation"),
            (4, "wrong-worker"),
            (5, 2),
        ):
            changed = list(arguments)
            changed[index] = other
            assert db.execute(query, changed).fetchone() == (None,)
        db.execute("UPDATE lattice_jobs SET lease_until=clock_timestamp() WHERE worker_id='structure-worker'")
        assert db.execute(query, arguments).fetchone() == (None,)


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_only_current_managed_grant_for_the_deployment_issuer_is_eligible(
    retained_pdf, source_database
):
    from datetime import UTC, datetime, timedelta

    from koinon.corporate_identity.entities import CorporateGrant, CorporateMapping, CorporateProvider

    _, uri, _, _ = retained_pdf
    _, _, engine = source_database
    with psycopg.connect(uri) as db:
        upgrade_and_resume(db)
    with engine.begin() as db:
        db.execute(
            CorporateProvider.__table__.insert().values(
                id="provider",
                tenant_id="retained",
                kind="keycloak",
                name="Corporate",
                canonical_issuer="issuer",
                source_key="directory",
                status="active",
                created_by="issuer|admin",
                updated_by="issuer|admin",
            )
        )
        db.execute(
            CorporateMapping.__table__.insert().values(
                id="group-mapping",
                provider_id="provider",
                tenant_id="retained",
                group_id="editors",
                group_name="Editors",
                role="editor",
                workspace_id="workspace",
                enabled=True,
                revision=1,
            )
        )
        db.execute(
            CorporateGrant.__table__.insert().values(
                id="grant",
                provider_id="provider",
                mapping_id="group-mapping",
                tenant_id="retained",
                subject="issuer|alice",
                external_subject="alice",
                workspace_id="workspace",
                role="editor",
                policy_revision=1,
                mapping_revision=1,
                active=True,
                observed_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
    with psycopg.connect(uri) as db:
        query = (
            "SELECT koinon_adoption.verifier_candidate('retained','updated-run','updated-work',"
            "'updated-observation','structure-worker',1)"
        )
        assert db.execute(query).fetchone() == (None,)
        db.execute("UPDATE koinon_adoption.identity_policy SET canonical_issuer='wrong-issuer'")
        assert db.execute(query).fetchone() == (None,)
        db.execute("UPDATE koinon_adoption.identity_policy SET canonical_issuer='issuer'")
        assert db.execute(query).fetchone()[0]["producer"]["attempt_id"] == "attempt"
        for mutation in (
            "UPDATE koinon_identity_grants SET expires_at=clock_timestamp()",
            "UPDATE koinon_identity_grants SET active=false",
            "UPDATE koinon_identity_mappings SET enabled=false",
            "UPDATE koinon_identity_mappings SET revision=revision+1",
            "UPDATE koinon_identity_providers SET policy_revision=policy_revision+1",
        ):
            with db.transaction(force_rollback=True):
                db.execute(mutation)
                assert db.execute(query).fetchone() == (None,)
