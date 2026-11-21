# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Read a source-bearing remembered result through the signed API and deployed data roles."""

import json
from contextlib import closing
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import boto3
import httpx
import jwt
import psycopg
import pytest
from flycanon.core.services.storage.s3 import S3ObjectStore
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from koinon.answers.release_backfill import MaintenanceUnit
from koinon.answers.release_proof_dtos import ReleaseProjectionClaim
from koinon.app import create_application
from koinon.assistants.entities import ToolResult
from koinon.catalog.entities import Membership
from koinon.security.oidc import IdentityTokenValidator
from tests.answers.test_release_proof_postgres import insert_release, seed, seed_memory
from tests.assistants.test_recorded_memory_composition import product_api_values, publish_recorded_answer
from tests.assistants.test_recorded_memory_recipient_postgres import (
    bind_source,
    retained_share,
    store_document,
)
from tests.integrations.content_sources.test_source_migration_postgres import process_role_urls
from tests.integrations.content_sources.test_source_migration_postgres import (
    source_database as source_database,
)
from tests.security.test_identity import ISSUER, KEY, token

pytestmark = pytest.mark.integration


def storage_configuration(minio, monkeypatch):
    admin, config = minio
    bucket, prefix = "retained-bucket", uuid4().hex
    admin.put_object_lock_configuration(
        Bucket=bucket,
        ObjectLockConfiguration={
            "ObjectLockEnabled": "Enabled",
            "Rule": {"DefaultRetention": {"Mode": "COMPLIANCE", "Days": 1}},
        },
    )
    marker = json.dumps({"account": "minio-qualification", "installation": str(uuid4())}).encode()
    marker_key = f"{prefix}/.koinon/installation"
    version = admin.put_object(Bucket=bucket, Key=marker_key, Body=marker)["VersionId"]
    marker_hash = sha256(marker).hexdigest()
    data = f"arn:aws:s3:::{bucket}/{prefix}/*"
    read = {
        "Effect": "Allow",
        "Action": ["s3:GetObjectVersion", "s3:GetObjectRetention", "s3:GetObject"],
        "Resource": data,
    }
    with closing(boto3.client("sts", **config)) as sts:

        def credential(role, statements):
            return sts.assume_role(
                RoleArn=f"arn:aws:iam::123456789012:role/{role}",
                RoleSessionName=role,
                Policy=json.dumps({"Version": "2012-10-17", "Statement": statements}),
                DurationSeconds=900,
            )["Credentials"]

        creds = credential("canon-reader", [read])
        ingest = credential(
            "canon-writer",
            [
                read,
                {"Effect": "Allow", "Action": "s3:PutObject", "Resource": data},
                {
                    "Effect": "Deny",
                    "Action": "s3:PutObject",
                    "Resource": f"arn:aws:s3:::{bucket}/{prefix}/.koinon/*",
                },
            ],
        )
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", creds["AccessKeyId"])
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", creds["SecretAccessKey"])
    monkeypatch.setenv("AWS_SESSION_TOKEN", creds["SessionToken"])
    monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)
    settings = dict(
        backend="s3",
        s3_bucket=bucket,
        s3_prefix=prefix,
        s3_region=config["region_name"],
        s3_endpoint_url=config["endpoint_url"],
        s3_installation_version=version,
        s3_installation_sha256=marker_hash,
    )
    writer = S3ObjectStore(
        bucket,
        prefix,
        client=boto3.client(
            "s3",
            **{
                **config,
                "aws_access_key_id": ingest["AccessKeyId"],
                "aws_secret_access_key": ingest["SecretAccessKey"],
                "aws_session_token": ingest["SessionToken"],
            },
        ),
        installation_version=version,
        installation_sha256=marker_hash,
    )
    return settings, writer


async def test_each_installation_reads_its_own_storage_marker(minio, monkeypatch):
    monkeypatch.setattr(boto3, "DEFAULT_SESSION", None)
    for _ in range(2):
        settings, writer = storage_configuration(minio, monkeypatch)
        await writer.close()
        reader = S3ObjectStore(
            settings["s3_bucket"],
            settings["s3_prefix"],
            region=settings["s3_region"],
            endpoint_url=settings["s3_endpoint_url"],
        )
        try:
            marker = await reader.get(".koinon/installation")
        finally:
            await reader.close()
        assert sha256(marker).hexdigest() == settings["s3_installation_sha256"]


async def historical_answer(context, db, roles, writer):
    other, part = await publish_recorded_answer(
        context, db, roles["KOINON_ANSWER_PUBLISHER_DATABASE_URL"], False
    )
    await store_document(context, db, other, part, version_writer=writer)
    previous, current = (seed(db, conversation=other) for _ in range(2))
    source = other.payload["source_manifest"]["sources"][0]
    bind_source(db, current, source)
    remembered_id = uuid4().hex
    with db.engine.begin() as conn:
        previous.payload.update(
            asset_ids=[part.document_id],
            source_manifest={"version": 1, "complete": True, "sources": [source, source]},
        )
        conn.execute(
            ToolResult.__table__.insert().values(
                id=remembered_id,
                run_id=previous.ids["run"],
                kind="search",
                payload=previous.payload,
            )
        )
    previous.ids["pin"] = remembered_id
    seed_memory(db, current, remembers=previous)
    with psycopg.connect(db.url) as setup:
        insert_release(setup, current)
        assert setup.execute(
            "SELECT count(*) FROM koinon_recorded.part_targets WHERE result_id=%s", (remembered_id,)
        ).fetchone() == (2,)
    maintenance = roles["KOINON_ANSWER_MAINTENANCE_DATABASE_URL"]
    with psycopg.connect(
        maintenance.set(drivername="postgresql").render_as_string(hide_password=False)
    ) as worker:
        claim = ReleaseProjectionClaim.model_validate(
            worker.execute(
                "SELECT public.koinon_claim_release_coverage(%s,'claim',%s,NULL)",
                (current.ids["run"], current.ids["tenant"]),
            ).fetchone()[0]
        )
    native = create_async_engine(maintenance.set(drivername="postgresql+asyncpg"))
    try:
        for _ in range(3):
            async with AsyncSession(native) as session, session.begin():
                unit = MaintenanceUnit(session)
                (cursor,) = await unit.candidates(claim, limit=1)
                claim, outcome = await unit.process(claim, cursor)
            if cursor.release_result_id == current.ids["release"]:
                assert outcome in {"projected", "already_present"}
                break
        else:
            pytest.fail("The historical release was not eligible for original publication")
    finally:
        await native.dispose()
    with psycopg.connect(db.url) as setup:
        assert setup.execute(
            "SELECT count(*) FROM koinon_recorded.memory_source_originals WHERE release_id=%s",
            (current.ids["release"],),
        ).fetchone() == (2,)
    return current, part


async def test_signed_historical_part_uses_real_minio_and_current_reader_permission(
    minio, source_database, monkeypatch, tmp_path
):
    settings, writer = storage_configuration(minio, monkeypatch)
    monkeypatch.setenv("FLYQUERY_OBJECT_STORE_BASE", str(tmp_path / "structured"))
    key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    key.update(kid="test-key", use="sig", alg="RS256")
    init = IdentityTokenValidator.__init__

    def local_keys(self, uri, **kwargs):
        kwargs["jwks_fetcher"] = lambda uri, **limits: json.dumps({"keys": [key]}).encode()
        init(self, uri, **kwargs)

    monkeypatch.setattr(IdentityTokenValidator, "__init__", local_keys)
    with process_role_urls(source_database[0], tmp_path, monkeypatch) as roles:
        config = product_api_values(roles)
        config["koinon"]["storage"] = {"documents": settings}
        config["koinon"]["security"].update(
            issuer=ISSUER, jwks_uri=ISSUER + "/keys", api_audience="koinon-api"
        )
        app = create_application(config)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
            ) as web,
        ):
            db = SimpleNamespace(
                engine=source_database[2], url=source_database[0].render_as_string(hide_password=False)
            )
            case, part = await historical_answer(app.state.context, db, roles, writer)
            await writer.close()
            selection = await retained_share(app.state.context, db, case, consent=True)
            endpoint = f"/api/v1/tenants/{case.ids['tenant']}/evidence/recorded-document/read"
            body = {"source_reference_id": "source-a", "context": selection}
            headers = {"Authorization": "Bearer " + token(sub="recipient")}

            async def read():
                return await web.post(endpoint, json=body, headers=headers)

            assert (await read()).status_code == 403
            with db.engine.begin() as conn:
                conn.execute(
                    Membership.__table__.insert().values(
                        id="recipient",
                        subject=ISSUER + "|recipient",
                        tenant_id=case.ids["tenant"],
                        role="admin",
                        active=True,
                    )
                )
            from flycanon.core.services.sources.lineage.service import DocumentLineage
            from pyfly.data.transaction import current_unit_of_work

            calls = []

            def observe_storage(model, **kwargs):
                calls.append((model.name, current_unit_of_work("primary"), current_unit_of_work("canon")))

            store = app.state.context.get_bean(DocumentLineage).store
            store._client.meta.events.register("before-call.s3", observe_storage)
            try:
                response = await read()
            finally:
                store._client.meta.events.unregister("before-call.s3", observe_storage)
            assert {"GetObject", "HeadObject"} <= {name for name, _, _ in calls}
            assert all(primary is None and canon is None for _, primary, canon in calls)
            assert response.status_code == 200, response.text
            assert (response.json()["text"], response.json()["sha256"]) == (part.text, part.sha256)
            from flycanon.models.entities.source import SourceRow

            from koinon.knowledge.source_integrity_storage import HistoricalPartStorage

            async def denied():
                response = await read()
                assert response.status_code == 403 and part.text not in response.text

            # Skip a required native artifact verification while preserving the returned text.
            lineage = app.state.context.get_bean(DocumentLineage)
            verified = lineage._verified
            with monkeypatch.context() as changes:
                skipped = []

                async def omit_first_input(artifact, maximum, *, read_content=True):
                    if not read_content and not skipped:
                        skipped.append(artifact["id"])
                        return None
                    return await verified(artifact, maximum, read_content=read_content)

                changes.setattr(lineage, "_verified", omit_first_input)
                await denied()
                assert len(skipped) == 1

            # Another writer changes and restores the native row immediately before final admission.
            verify_storage = HistoricalPartStorage.verify_storage
            with monkeypatch.context() as changes:
                changed = []

                async def native_change(fence):
                    await verify_storage(fence)
                    with db.engine.begin() as conn:
                        for status in ("pending", "ingested"):
                            conn.execute(
                                update(SourceRow)
                                .where(SourceRow.id == part.native_source_id)
                                .values(status=status)
                            )
                    changed.append(True)

                changes.setattr(HistoricalPartStorage, "verify_storage", native_change)
                await denied()
                assert changed == [True]

            with monkeypatch.context() as changes:

                async def unrelated_membership(fence):
                    await verify_storage(fence)
                    with db.engine.begin() as conn:
                        conn.execute(
                            Membership.__table__.insert().values(
                                id=uuid4().hex,
                                subject="another-reader",
                                tenant_id=case.ids["tenant"],
                                role="viewer",
                                active=True,
                            )
                        )

                changes.setattr(HistoricalPartStorage, "verify_storage", unrelated_membership)
                response = await read()
                assert response.status_code == 200 and response.json()["sha256"] == part.sha256

            with monkeypatch.context() as changes:
                revoked_and_restored = []

                async def restore_grant(fence):
                    await verify_storage(fence)
                    for active in (False, True):
                        with db.engine.begin() as conn:
                            conn.execute(
                                update(Membership).where(Membership.id == "recipient").values(active=active)
                            )
                    revoked_and_restored.append(True)

                changes.setattr(HistoricalPartStorage, "verify_storage", restore_grant)
                await denied()
                assert revoked_and_restored == [True]

            from datetime import UTC, datetime, timedelta

            from koinon.tokens.entities import PersonalToken

            credential = uuid4().hex
            with db.engine.begin() as conn:
                conn.execute(
                    PersonalToken.__table__.insert().values(
                        id=credential,
                        tenant_id=case.ids["tenant"],
                        subject="issuer|owner",
                        name="Historical share credential",
                        prefix="test",
                        token_hash=sha256(credential.encode()).hexdigest(),
                        scopes=["catalog:read", "shares:write"],
                        expires_at=datetime.now(UTC) + timedelta(hours=1),
                    )
                )
            with monkeypatch.context() as changes:
                token_share = await retained_share(
                    app.state.context, db, case, consent=True, creator=credential
                )
                changes.setitem(body, "context", token_share)
                assert (await read()).status_code == 200

                async def restore_token(fence):
                    await verify_storage(fence)
                    for value in (datetime.now(UTC), None):
                        with db.engine.begin() as conn:
                            conn.execute(
                                update(PersonalToken)
                                .where(PersonalToken.id == credential)
                                .values(revoked_at=value)
                            )

                changes.setattr(HistoricalPartStorage, "verify_storage", restore_token)
                await denied()

            # Revoke the authenticated recipient between the last provider read and the local release fence.
            with monkeypatch.context() as changes:
                revoked = []

                async def revoke_after_storage(fence):
                    await verify_storage(fence)
                    with db.engine.begin() as conn:
                        conn.execute(
                            update(Membership).where(Membership.id == "recipient").values(active=False)
                        )
                    revoked.append(True)

                changes.setattr(HistoricalPartStorage, "verify_storage", revoke_after_storage)
                await denied()
                assert revoked == [True]
            await denied()
