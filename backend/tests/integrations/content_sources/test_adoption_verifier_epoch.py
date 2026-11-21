# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0

import pytest
from flycanon.models.entities.source import SourceRow
from sqlalchemy import text
from test_source_migration_postgres import load
from test_source_migration_postgres import source_database as source_database

pytestmark = pytest.mark.integration


def test_verifier_epoch_is_scoped_and_observes_a_change_and_restore(source_database):
    target, _, engine = source_database
    load("deploy/migrate.py").migrate(target.render_as_string(hide_password=False))
    with engine.begin() as conn:
        conn.execute(
            SourceRow.__table__.insert().values(
                id="adopt-epoch",
                tenant_id="folder",
                workspace_id="w",
                filename="file.md",
                kind="markdown",
                status="ingested",
                content_sha256="a" * 64,
            )
        )
        observe = text("SELECT public.canon_adoption_document_epoch('folder','w','adopt-epoch')")
        assert conn.scalar(observe) is None
        conn.execute(
            text(
                "SELECT set_config('app.tenant_id','folder',true),set_config('app.workspace_id','other',true)"
            )
        )
        assert conn.scalar(observe) is None
        conn.execute(text("SELECT set_config('app.workspace_id','w',true)"))
        original = conn.scalar(observe)
        assert set(original) == {"installation", "epoch", "truncations"}
        for name in ("different.md", "file.md"):
            conn.execute(
                text("UPDATE canon_sources SET filename=:name WHERE id='adopt-epoch'"), {"name": name}
            )
        restored = conn.scalar(observe)
        assert restored["epoch"] > original["epoch"]
        assert restored["installation"] == original["installation"]
        assert (
            conn.scalar(
                text(
                    "SELECT has_function_privilege('public',"
                    "'public.canon_adoption_document_epoch(text,text,text)','EXECUTE')"
                )
            )
            is False
        )
