# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Primary transaction effects, backed by an actual colocated Canon content epoch."""

from dataclasses import replace

import psycopg
import pytest
from flycanon.models.entities.source import SourceRow
from psycopg import sql
from test_adopted_folder_outcomes_postgres import (
    prepare_replacement,
    rename_adopted,
)
from test_adopted_folder_outcomes_postgres import (
    published_folder_placement as published_folder_placement,
)
from test_adoption_verifier_native import verification_logins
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
from test_source_migration_postgres import load

from koinon.integrations.content_sources.adoption_documents import NativeCompleteness
from koinon.integrations.content_sources.adoption_verification import ObservedProviderFile
from koinon.integrations.content_sources.adoption_work import AdoptionWork

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("retained_pdf", ["Report.pdf", "Renamed.pdf"], indirect=True)
async def test_authenticated_finish_and_atomic_consume(retained_pdf, source_database):
    _, uri, _, filename = retained_pdf
    target, publisher, engine = source_database
    load("deploy/migrate.py").migrate(target.render_as_string(hide_password=False))
    with psycopg.connect(uri) as setup:
        upgrade_and_resume(setup)
        setup.execute(
            "INSERT INTO lattice_memberships(id,subject,tenant_id,workspace_id,role,active,created_at) "
            "VALUES('editor','issuer|alice','retained','workspace','editor',true,now())"
        )
        if filename == "Renamed.pdf":
            setup.execute(
                "UPDATE koinon_content_sync_work SET error_code='SOURCE_METADATA_PENDING' "
                "WHERE id='updated-work'"
            )
        load("deploy/provision_roles.py").grant_folder_verifier_consumer(setup, publisher)
    with engine.begin() as setup:
        setup.execute(
            SourceRow.__table__.insert().values(
                id="native-source",
                tenant_id="retained",
                workspace_id="native-space",
                filename="Report.pdf",
                kind="pdf",
                status="ingested",
                content_sha256="d" * 64,
            )
        )
    with psycopg.connect(uri) as setup:
        setup.execute(
            "SELECT set_config('app.tenant_id','retained',true),"
            "set_config('app.workspace_id','native-space',true)"
        )
        stamp = setup.execute(
            "SELECT canon_adoption_document_epoch('retained','native-space','native-source')"
        ).fetchone()[0]
    work = AdoptionWork(
        "retained", "updated-run", "updated-work", "updated-observation", "structure-worker", 1
    )
    remote = ObservedProviderFile(
        "google_drive", "provider-alice", None, "drive", "remote-file", "v1", 1, "d" * 64, 7
    )
    complete = NativeCompleteness("native-extraction", "8" * 64)

    def consume(db, item, purpose, evidence):
        return db.execute(
            "SELECT public.koinon_consume_folder_verification(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                item.tenant_id,
                item.run_id,
                item.work_id,
                item.observation_id,
                item.worker_id,
                item.job_attempt,
                purpose,
                evidence.sha256,
                evidence.size,
            ),
        ).fetchone()[0]

    with verification_logins(target) as records:
        try:
            candidate = await records.candidate(work)
            if filename == "Renamed.pdf":
                assert await records.finish(work, candidate, stamp, complete, remote) == "metadata"
                with psycopg.connect(uri) as db:
                    with (
                        pytest.raises(
                            psycopg.errors.CheckViolation, match="fresh folder verification required"
                        ),
                        db.transaction(),
                    ):
                        db.execute("UPDATE lattice_memberships SET active=false WHERE id='editor'")
                        consume(db, work, "metadata", remote)
                    with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                        consume(db, work, "metadata", replace(remote, sha256="f" * 64))
                    with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                        consume(db, work, "metadata", remote)
                        db.execute("SET CONSTRAINTS ALL IMMEDIATE")
                    with db.transaction():
                        db.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(publisher)))
                        consume(db, work, "metadata", remote)
                        db.execute("RESET ROLE")
                        rename_adopted(db)
                with psycopg.connect(uri) as db:
                    assert db.execute(
                        "SELECT changed FROM koinon_content_sync_completion_evidence "
                        "WHERE work_id='updated-work'"
                    ).fetchone() == (True,)
                return
            from sqlalchemy.exc import IntegrityError

            with psycopg.connect(uri) as db:
                db.execute("UPDATE lattice_memberships SET active=false WHERE id='editor'")
            with pytest.raises(IntegrityError, match="folder proof changed"):
                await records.finish(work, candidate, stamp, complete, remote)
            with psycopg.connect(uri) as db:
                db.execute("UPDATE lattice_memberships SET active=true WHERE id='editor'")
            await settle_pending_scan(records, work, stamp, complete, remote, uri)
            with psycopg.connect(uri) as db:
                assert db.execute(
                    "SELECT changed FROM koinon_content_sync_completion_evidence WHERE work_id='updated-work'"
                ).fetchone() == (False,)
                previous = candidate["producer"]["effective_revision"]
                prepare_replacement(db, previous)
            changed = replace(work, work_id="replace-work", observation_id="replace-observation")
            current = replace(remote, remote_version="v2", sha256="e" * 64, size=8)
            candidate = await records.candidate(changed)
            assert await records.finish(changed, candidate, stamp, complete, current) == "replace"
            with psycopg.connect(uri) as db, pytest.raises(psycopg.errors.CheckViolation), db.transaction():
                consume(db, changed, "replace", current)
                db.execute("SET CONSTRAINTS ALL IMMEDIATE")
            await reserve_verified_document(target, changed, current, publisher)
            with psycopg.connect(uri) as db:
                assert db.execute(
                    "SELECT count(*) FROM koinon_adoption.replacement_predecessors "
                    "WHERE attempt_id='replacement-attempt'"
                ).fetchone() == (1,)
        finally:
            await records.close()


async def settle_pending_scan(records, work, stamp, complete, remote, uri):
    from sqlalchemy.exc import IntegrityError

    # A resumed scan creates a pending generation from the historical producer.
    # A terminal origin cannot be revived, even with a fresh native witness.
    with psycopg.connect(uri) as db:
        db.execute("UPDATE koinon_content_objects SET state='removed' WHERE id='origin'")
    candidate = await records.candidate(work)
    violation = "adopted completion requires fresh exact publication and placement"
    with pytest.raises(IntegrityError, match=violation):
        await records.finish(work, candidate, stamp, complete, remote)

    with psycopg.connect(uri) as db:
        assert db.execute("SELECT state FROM koinon_content_objects WHERE id='origin'").fetchone() == (
            "removed",
        )
        db.execute(
            "UPDATE koinon_content_objects SET state='pending', remote_ancestry_json='[]' WHERE id='origin'"
        )
    candidate = await records.candidate(work)
    with pytest.raises(IntegrityError, match=violation):
        await records.finish(work, candidate, stamp, complete, remote)

    with psycopg.connect(uri) as db:
        assert db.execute("SELECT state FROM koinon_content_objects WHERE id='origin'").fetchone() == (
            "pending",
        )
        assert db.execute(
            "SELECT count(*) FROM koinon_content_sync_completion_evidence WHERE work_id=%s", (work.work_id,)
        ).fetchone() == (0,)
        db.execute(
            "UPDATE koinon_content_objects o SET remote_ancestry_json=e.event_json->'ancestry' "
            "FROM koinon_content_sync_observations e WHERE o.id='origin' AND e.id=%s",
            (work.observation_id,),
        )
    candidate = await records.candidate(work)
    assert await records.finish(work, candidate, stamp, complete, remote) == "settled"
    with psycopg.connect(uri) as db:
        assert db.execute("SELECT state FROM koinon_content_objects WHERE id='origin'").fetchone() == (
            "imported",
        )


async def reserve_verified_document(target, work, remote, publisher):
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from koinon.catalog.entities import CatalogEntry
    from koinon.integrations.content_sources.adoption_work import consume_verified_effect
    from koinon.integrations.content_sources.import_entities import SourceImportAttempt
    from koinon.integrations.content_sources.publication_baselines import SourcePublicationBaselines
    from koinon.integrations.content_sources.publication_entities import SourcePublicationBaseline
    from koinon.integrations.content_sources.sync_entities import SourceSyncWork
    from koinon.knowledge.bulk.ports import SourceIntakeAdmission, SourceIntakeItem

    engine = create_async_engine(target.set(drivername="postgresql+psycopg"))
    try:
        async with AsyncSession(engine) as session, session.begin():
            await session.execute(
                text(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(publisher)).as_string())
            )
            await consume_verified_effect(session, work, "replace", remote.sha256, remote.size)
            await session.execute(text("RESET ROLE"))
            previous = await session.get(SourcePublicationBaseline, "attempt")
            prior = await session.get(SourceImportAttempt, "attempt")
            attempt = SourceImportAttempt(
                **{
                    name: getattr(prior, name)
                    for name in (
                        "tenant_id",
                        "mapping_id",
                        "object_id",
                        "provider",
                        "external_subject",
                        "external_tenant",
                        "drive_id",
                        "remote_item_id",
                        "source_id",
                        "asset_id",
                    )
                },
                id="replacement-attempt",
                generation=3,
                mapping_revision=2,
                processing_resolution_id="replace-resolution",
                content_operation_id="replacement",
                remote_version=remote.remote_version,
                sha256=remote.sha256,
                size_bytes=remote.size,
            )
            session.add(attempt)
            await session.flush()
            records = SourcePublicationBaselines(session)
            header = SourcePublicationBaseline(
                attempt_id=attempt.id,
                tenant_id=attempt.tenant_id,
                workspace_id="workspace",
                project_id="project",
                mapping_id=attempt.mapping_id,
                object_id=attempt.object_id,
                source_id=attempt.source_id,
                asset_id=attempt.asset_id,
                producer_kind="replace_document",
                previous_attempt_id="attempt",
                **await records.processing_evidence(attempt),
            )
            session.add(header)
            await session.flush()
            version = await session.get(CatalogEntry, "replacement")
            version.metadata_json = {
                **version.metadata_json,
                "_koinon_source_replacement": dict(
                    schema="koinon.source-replacement-producer.v1",
                    attempt_id=attempt.id,
                    previous_attempt_id="attempt",
                    baseline_sha256=None,
                    native_workspace_id="native-space",
                    native_dataset_id=None,
                    native_file_id=None,
                    previous_index_id=None,
                    members=[],
                ),
            }
            row = await session.get(SourceSyncWork, work.work_id)
            row.attempt_id, row.status, row.error_code = attempt.id, "processing", None
            await session.flush()
            await records.pin_existing_targets(header, previous)
            admission = SourceIntakeAdmission(
                "retained",
                "issuer|alice",
                "mapping",
                2,
                1,
                work.run_id,
                ("workspace", "project", "folder"),
                (SourceIntakeItem("origin", 3, "v2", work.observation_id, work.work_id, 2, 0, "a" * 64),),
            )
            await records.freeze_replacement(attempt, admission)
    finally:
        await engine.dispose()
