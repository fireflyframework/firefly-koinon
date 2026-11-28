# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A paused folder must use the verifier before adopting a populated policy."""

from uuid import uuid4

import psycopg
import pytest
from flycanon.models.entities.source import SourceRow
from psycopg.types.json import Jsonb
from test_folder_adoption_schema_postgres import (
    pause_legacy_folder,
)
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
from test_source_migration_postgres import load
from test_validation_postgres import capture, header
from test_validation_postgres import validations as validations

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_paused_challenge_binds_validation_and_rejects_missing_evidence(
    retained_pdf, validations, source_database
):
    _, uri, _, _ = retained_pdf
    target, _, engine = source_database
    load("deploy/migrate.py").migrate(target.render_as_string(hide_password=False))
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
    with psycopg.connect(uri) as db:
        request = {**pause_legacy_folder(db), "recursive": True}
        baseline = db.execute("SELECT koinon_adoption.paused_policy('retained','mapping')").fetchone()[0]
        db.execute(
            "INSERT INTO lattice_memberships(id,subject,tenant_id,workspace_id,role,active,created_at) "
            "VALUES('reviewer','issuer|alice','retained','workspace','editor',true,now())"
        )
        db.commit()
        validation = header(
            api_version=2, mapping_id="mapping", expected_revision=baseline["mapping_revision"]
        )
        validation.connection_revision = baseline["connection_revision"]
        async with validations.begin() as session:
            session.add(validation)
            await session.flush()
            val_id, session_hash = validation.id, validation.session_hash

        await capture(validations, validation)
        for action in (
            "state='verifying',enumeration_complete=true",
            "state='checking_changes'",
            "state='complete',manifest_sha256=repeat('1',64)",
        ):
            db.execute(
                f"UPDATE koinon_content_mapping_validations SET {action},revision=revision+1 WHERE id=%s",
                (val_id,),
            )
        operation = uuid4()
        begin = (
            "SELECT koinon_adoption.begin_paused('retained','issuer|alice','mapping',%s,%s,'review',%s,%s,1)"
        )
        args = (val_id, operation, session_hash, Jsonb(request))
        challenge = db.execute(begin, args).fetchone()[0]
        assert challenge["object_ids"] == ["origin"]
        assert db.execute(begin, args).fetchone()[0] == challenge
        token = challenge["challenge_id"]
        assert (
            db.execute("SELECT koinon_adoption.paused_candidate(%s,'origin')", (token,)).fetchone()[0][
                "producer"
            ]["attempt_id"]
            == "attempt"
        )
        assert db.execute("SELECT koinon_adoption.paused_candidate(%s,'other')", (token,)).fetchone() == (
            None,
        )
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(
                "SELECT koinon_adoption.consume_paused(%s,'retained','issuer|alice','mapping',"
                "%s,%s,'review',%s,%s)",
                (token, *args),
            )
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(begin, (val_id, operation, "e" * 64, Jsonb(request)))
        assert db.execute("SELECT count(*) FROM koinon_adoption.verifications").fetchone() == (0,)
        c = db.execute("SELECT koinon_adoption.paused_candidate(%s,'origin')", (token,)).fetchone()[0]
        db.execute(
            "SELECT set_config('app.tenant_id','retained',true),"
            "set_config('app.workspace_id','native-space',true)"
        )
        stamp = db.execute(
            "SELECT canon_adoption_document_epoch('retained','native-space','native-source')"
        ).fetchone()[0]
        finish = "SELECT koinon_adoption.finish_paused(%s,'origin',%s,%s,'qualified',%s,%s,%s)"
        finish_args = (
            token,
            Jsonb(c),
            Jsonb(stamp),
            "2" * 64,
            c["producer"]["sha256"],
            c["producer"]["size_bytes"],
        )
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(finish, (*finish_args[:-1], 0))
        assert stamp is not None
        assert c["producer"]["size_bytes"] > 0
        assert c["authority_epoch"] is not None
        assert c == db.execute("SELECT koinon_adoption.paused_candidate(%s,'origin')", (token,)).fetchone()[0]
        db.execute(finish, finish_args)
        assert db.execute(begin, args).fetchone()[0] == {"challenge_id": token, "object_ids": []}
        consume = (
            "SELECT koinon_adoption.consume_paused(%s,'retained','issuer|alice','mapping',"
            "%s,%s,'review',%s,%s)"
        )
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(consume, (token, val_id, uuid4(), session_hash, Jsonb(request)))
        with pytest.raises(psycopg.errors.CheckViolation, match="exceeds review limit"), db.transaction():
            db.execute(
                "INSERT INTO koinon_content_objects"
                "(id,tenant_id,mapping_id,item_id,generation,mapping_revision,state,updated_at) "
                "VALUES('second','retained','mapping','new-file',1,1,'pending',now())"
            )
            db.execute(consume, (token, *args))
        db.execute(consume, (token, *args))
        result = db.execute(
            "SELECT koinon_adoption.population('retained','issuer|alice','mapping',%s,100)", (Jsonb(request),)
        ).fetchone()[0]
        assert result["retained_count"] == 1
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(consume, (token, *args))
        db.commit()
        with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
            db.execute(
                "SELECT koinon_adoption.population('retained','issuer|alice','mapping',%s,100)",
                (Jsonb(request),),
            )
