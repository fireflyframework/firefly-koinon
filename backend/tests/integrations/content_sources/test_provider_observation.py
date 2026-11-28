# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""A verifier can receive an observation only from the credential-owning host."""

import asyncio
import base64
import json
import os
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from provider_http_fixture import PDF, Entry
from provider_http_fixture import provider_http as provider_http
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

from koinon.integrations.content_sources.adoption_verification import ObservedProviderFile
from koinon.integrations.content_sources.adoption_work import AdoptionWork
from koinon.integrations.content_sources.credentials import SourceCredentialVault
from koinon.integrations.content_sources.provider_observation import (
    ObservationUnavailable,
    ProviderObservationClient,
    ProviderObservationSocket,
)
from koinon.integrations.content_sources.provider_observation_host import DelegatedProviderObservation
from koinon.integrations.content_sources.registrations import SourceRegistrations
from koinon.integrations.content_sources.settings import ContentSourceSettings

WORK = AdoptionWork("tenant", "run", "work", "obs", "worker", 2)
EXPECTED_SHA = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"


@pytest.fixture
def socket_dir():
    # Keep the address inside the Unix kernel's short sockaddr_un path limit.
    with TemporaryDirectory(prefix="kobs", dir="/tmp") as folder:
        yield Path(folder)


class Candidates:
    def __init__(self, value, revoke):
        self.value, self.revoke, self.calls = value, revoke, 0

    async def candidate(self, work):
        self.calls += 1
        return self.value if work == WORK and not (self.revoke and self.calls > 1) else None


def authority(settings, provider):
    settings.providers = {
        provider: {
            "client_id": "client",
            "client_secret": "fixture",
            "redirect_uri": "https://koinon.example/callback",
            **({"tenant_id": "a1111111-1111-4111-b111-111111111111"} if provider == "sharepoint" else {}),
        }
    }
    vault, registrations = SourceCredentialVault(settings), SourceRegistrations(settings)
    encrypted = vault.encrypt(
        "tenant",
        "owner",
        "connection",
        "grant",
        {
            "access_token": "access-one",
            "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).timestamp(),
        },
    )
    return {
        "tenant_id": "tenant",
        "owner": "owner",
        "connection_id": "connection",
        "connection_revision": 4,
        "provider": provider,
        "remote_subject": "subject",
        "remote_tenant": None,
        "drive_id": "drive",
        "item_id": "file",
        "remote_version": "v1",
        "root_id": "selected",
        "ancestry": ["selected"],
        "root_ancestry": ["selected", "drive"],
        "config_fingerprint": registrations.get(provider).fingerprint,
        "credential": base64.b64encode(encrypted).decode(),
    }


@pytest.mark.parametrize("provider", ["google_drive", "sharepoint"])
@pytest.mark.parametrize("change", ["unchanged", "revoke_after_read", "moved", "replaced", "missing"])
async def test_verifier_observes_only_the_admitted_current_file(socket_dir, provider_http, provider, change):
    settings = ContentSourceSettings(master_key=base64.urlsafe_b64encode(os.urandom(32)).decode())
    row = authority(settings, provider)
    records = Candidates(row, change == "revoke_after_read")
    if change != "missing":
        provider_http.put(
            Entry(
                "file",
                "read.pdf",
                "drive" if change == "moved" else "selected",
                PDF,
                b"abc",
                "v2" if change == "replaced" else "v1",
            )
        )
    observer = DelegatedProviderObservation(records, provider_http, settings)
    path = str(socket_dir / "host.sock")
    listener = ProviderObservationSocket(observer, peer_uid=os.getuid())
    server = await asyncio.start_unix_server(listener.handle, path, limit=1024)
    async with server:
        client = ProviderObservationClient(path, expected_uid=os.getuid())
        if change == "unchanged":
            observed = await client.observe(WORK)
            assert observed == ObservedProviderFile(
                provider, "subject", None, "drive", "file", "v1", 4, EXPECTED_SHA, 3
            )
        else:
            with pytest.raises(ObservationUnavailable, match="observation unavailable"):
                await client.observe(WORK)
            if change == "revoke_after_read":
                assert any(
                    query.get("alt") == "media" or path.endswith("/content")
                    for _, path, query in provider_http.requests
                )


@pytest.mark.parametrize("failure", ["untrusted_server", "untrusted_client", "injected_field"])
async def test_observation_rejects_the_wrong_peer_or_target(socket_dir, failure):
    class Observer:
        reached = False

        async def observe(self, work):
            self.reached = True
            raise AssertionError("Unauthorized work reached the provider")

    observer = Observer()
    path = str(socket_dir / "host.sock")
    uid = os.getuid()
    listener = ProviderObservationSocket(observer, peer_uid=uid + (failure == "untrusted_client"))
    async with await asyncio.start_unix_server(listener.handle, path, limit=1024):
        if failure == "injected_field":
            reader, writer = await asyncio.open_unix_connection(path)
            writer.write(json.dumps({**asdict(WORK), "item_id": "other"}).encode() + b"\n")
            await writer.drain()
            assert await reader.readline() == b"null\n"
            writer.close()
            await writer.wait_closed()
        else:
            with pytest.raises(ObservationUnavailable, match="observation unavailable"):
                await ProviderObservationClient(
                    path, expected_uid=uid + (failure == "untrusted_server")
                ).observe(WORK)
        assert not observer.reached


SHARED_FOLDER_ID = "shared-reports"


@pytest.fixture
def connection_installation(monkeypatch):
    """Save the registration and encrypted credential before the first publication."""
    import test_folder_processing_schema_postgres as policies
    import test_source_concurrency_postgres as seed
    import test_source_publication_baselines_postgres as legacy

    settings = ContentSourceSettings(master_key=base64.urlsafe_b64encode(os.urandom(32)).decode())
    registration = authority(settings, "google_drive")["config_fingerprint"]
    vault = SourceCredentialVault(settings)
    grant = vault.encrypt(
        "retained",
        "issuer|alice",
        "connection",
        "grant",
        {
            "access_token": "access-one",
            "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).timestamp(),
        },
    )
    original_connection, original_mapping = seed.PersonalSourceConnection, seed.SourceMapping
    monkeypatch.setattr(
        seed,
        "PersonalSourceConnection",
        lambda **values: original_connection(
            **{
                **values,
                "config_fingerprint": registration,
                "secret_ciphertext": grant,
            }
        ),
    )
    monkeypatch.setattr(
        seed,
        "SourceMapping",
        lambda **values: original_mapping(
            **{
                **values,
                "config_fingerprint": registration,
                "root_id": SHARED_FOLDER_ID,
            }
        ),
    )
    old_policy, new_request = legacy.policy, policies.accepted_request

    def saved_policy(connection, mapping="mapping", **values):
        values.update(ancestry=[SHARED_FOLDER_ID, "drive"])
        return old_policy(connection, mapping, **values)

    monkeypatch.setattr(legacy, "policy", saved_policy)
    monkeypatch.setattr(policies, "accepted_request", lambda: {**new_request(), "recursive": True})
    return settings


@pytest.mark.integration
@pytest.mark.parametrize("retained_pdf", ["Report.pdf"], indirect=True)
async def test_observer_login_reads_one_leased_file_and_loses_access_on_revocation(
    connection_installation,
    retained_pdf,
    source_database,
    provider_http,
):
    import secrets
    from uuid import uuid4

    import psycopg
    from psycopg import sql
    from test_folder_adoption_schema_postgres import upgrade_and_resume
    from test_source_migration_postgres import load

    from koinon.integrations.content_sources.provider_observation_host import ProviderObservationRecords

    _, uri, _, _ = retained_pdf
    target, _, _ = source_database
    role, password = "observe_" + uuid4().hex, secrets.token_urlsafe(32)
    login = target.set(username=role, password=password).render_as_string(hide_password=False)
    records = ProviderObservationRecords(login, role)
    work = AdoptionWork(
        "retained", "updated-run", "updated-work", "updated-observation", "structure-worker", 1
    )
    with psycopg.connect(uri) as db:
        verifier = db.pgconn.encrypt_password(password.encode(), role.encode(), b"scram-sha-256").decode()
        db.execute(
            sql.SQL("CREATE ROLE {} LOGIN NOINHERIT PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(verifier)
            )
        )
        db.commit()
        try:
            upgrade_and_resume(db)
            db.execute(sql.SQL("GRANT USAGE ON SCHEMA koinon_adoption TO {}").format(sql.Identifier(role)))
            db.execute(
                sql.SQL(
                    "GRANT EXECUTE ON FUNCTION koinon_adoption.provider_observation("
                    "text,text,text,text,text,integer) TO {}"
                ).format(sql.Identifier(role))
            )
            db.commit()
            with pytest.raises(ObservationUnavailable):
                await records.ready()
            provision = load("deploy/provision_roles.py")
            provision.grant_provider_observation(db, role)
            db.commit()
            await records.ready()
            db.execute(
                "INSERT INTO lattice_memberships(id,tenant_id,subject,workspace_id,role,active,created_at)"
                " VALUES('observer-test','retained','issuer|alice','workspace','editor',true,now())"
            )
            db.commit()
            provider_http.put(Entry(SHARED_FOLDER_ID, "Folder", "drive"))
            provider_http.put(Entry("remote-file", "Report.pdf", SHARED_FOLDER_ID, PDF, b"abc"))
            observer = DelegatedProviderObservation(records, provider_http, connection_installation)
            observed = await observer.observe(work)
            assert (observed.item_id, observed.sha256, observed.subject) == (
                "remote-file",
                EXPECTED_SHA,
                "provider-alice",
            )
            db.execute("UPDATE lattice_memberships SET active=false WHERE id='observer-test'")
            db.commit()
            requests_before = len(provider_http.requests)
            with pytest.raises(ObservationUnavailable):
                await observer.observe(work)
            assert len(provider_http.requests) == requests_before
            db.execute(
                sql.SQL("GRANT SELECT (secret_ciphertext) ON koinon_content_connections TO {}").format(
                    sql.Identifier(role)
                )
            )
            db.commit()
            with pytest.raises(ObservationUnavailable):
                await records.ready()
        finally:
            await records.engine.dispose()
            db.rollback()
            db.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
            db.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


@pytest.mark.parametrize("defect", ["expired", "another_connection", "registration_changed", "oversized"])
async def test_unusable_grant_or_size_prevents_downloading_content(socket_dir, provider_http, defect):
    from koinon.integrations.content_sources.provider_observation import MAX_FILE_BYTES

    settings = ContentSourceSettings(master_key=base64.urlsafe_b64encode(os.urandom(32)).decode())
    row = authority(settings, "google_drive")
    if defect in {"expired", "another_connection"}:
        expiry = datetime.now(UTC) + timedelta(minutes=-1 if defect == "expired" else 15)
        cipher = SourceCredentialVault(settings).encrypt(
            "tenant",
            "owner",
            "other" if defect == "another_connection" else "connection",
            "grant",
            {"access_token": "access-one", "expires_at": expiry.timestamp()},
        )
        row["credential"] = base64.b64encode(cipher).decode()
    elif defect == "registration_changed":
        settings.providers["google_drive"]["client_id"] = "replacement-client"

    class File(Entry):
        def metadata(self, google):
            value = super().metadata(google)
            if defect == "oversized":
                value["size"] = str(MAX_FILE_BYTES + 1)
            return value

    provider_http.put(File("file", "read.pdf", "selected", PDF, b"abc"))
    host = DelegatedProviderObservation(Candidates(row, False), provider_http, settings)
    listener = ProviderObservationSocket(host, peer_uid=os.getuid())
    path = str(socket_dir / "host.sock")
    async with await asyncio.start_unix_server(listener.handle, path, limit=1024):
        with pytest.raises(ObservationUnavailable):
            await ProviderObservationClient(path, expected_uid=os.getuid()).observe(WORK)
    assert all(query.get("alt") != "media" for _, _, query in provider_http.requests)
    if defect != "oversized":
        assert not provider_http.requests


def test_verifier_rejects_the_source_worker_as_its_provider_authority(monkeypatch):
    import pwd
    from types import SimpleNamespace

    from koinon.integrations.content_sources.provider_observation import configured_observer

    uid = os.geteuid()
    monkeypatch.setenv("KOINON_PROVIDER_OBSERVATION_USER", "observer-alias")
    monkeypatch.setenv("KOINON_FOLDER_VERIFIER_PEER_USER", "source-worker")
    monkeypatch.setenv("KOINON_FOLDER_VERIFIER_USER", "folder-reader")
    identities = {"observer-alias": uid + 1, "source-worker": uid + 1, "folder-reader": uid}
    monkeypatch.setattr(pwd, "getpwnam", lambda name: SimpleNamespace(pw_uid=identities[name]))
    with pytest.raises(ValueError, match="separate"):
        configured_observer()
