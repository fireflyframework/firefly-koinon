# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Exercise the installation's isolated folder-verification credential on PostgreSQL."""

import runpy
import secrets
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.integration


def test_folder_verifier_is_the_only_runtime_that_can_attest(monkeypatch):
    owned = runpy.run_path(str(ROOT / "backend/tests/private_postgres_socket.py"))["owned_bulk_database"]
    provisioner = runpy.run_path(str(ROOT / "deploy/provision_roles.py"))
    with owned("adoption_acl_") as url, ExitStack() as cleanup:
        pg = url.set(drivername="postgresql")
        uri = pg.render_as_string(hide_password=False)
        runpy.run_path(str(ROOT / "deploy/migrate.py"))["migrate"](uri)
        admin = cleanup.enter_context(psycopg.connect(uri, autocommit=True))
        monkeypatch.setenv("KOINON_MIGRATION_DATABASE_URL", uri)
        monkeypatch.delenv("KOINON_OIDC_ISSUER", raising=False)
        suffix = uuid4().hex[:12]
        logins = {}

        def remove(role):
            if admin.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone():
                admin.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))

        keys = [key for key, _, _ in provisioner["ROLES"]] + [
            "KOINON_ANSWER_PUBLISHER_DATABASE_URL",
            "KOINON_ANSWER_MAINTENANCE_DATABASE_URL",
            "KOINON_CLAIMED_DATABASE_URL",
            "KOINON_FOLDER_VERIFIER_DATABASE_URL",
            "KOINON_FOLDER_VERIFIER_CANON_DATABASE_URL",
            "KOINON_PROVIDER_OBSERVATION_DATABASE_URL",
        ]
        for index, key in enumerate(keys):
            name = f"folder_acl_{suffix}_{index}"
            login = pg.set(username=name, password=secrets.token_urlsafe(24))
            logins[key] = login
            monkeypatch.setenv(key, login.render_as_string(hide_password=False))
            cleanup.callback(remove, name)
        verifier = logins["KOINON_FOLDER_VERIFIER_DATABASE_URL"]
        canon_reader = logins["KOINON_FOLDER_VERIFIER_CANON_DATABASE_URL"]
        monkeypatch.setenv("KOINON_FOLDER_VERIFIER_CANON_DATABASE_ROLE", canon_reader.username)
        observer = logins["KOINON_PROVIDER_OBSERVATION_DATABASE_URL"]
        monkeypatch.setenv("KOINON_PROVIDER_OBSERVATION_DATABASE_ROLE", observer.username)
        executor = logins["KOINON_CLAIMED_DATABASE_URL"]
        monkeypatch.setenv("KOINON_FOLDER_VERIFIER_DATABASE_ROLE", verifier.username)
        monkeypatch.setenv("KOINON_CLAIMED_DATABASE_ROLE", executor.username)
        provision = provisioner["provision"]
        provision()
        assert admin.execute(
            "SELECT rolcanlogin FROM pg_roles WHERE rolname=%s", (verifier.username,)
        ).fetchone() == (True,)
        # Install each role first on a clean connection, and repeat public provisioning.
        for order in (("observer", "verifier"), ("verifier", "observer")):
            with admin.transaction(force_rollback=True):
                for kind in order:
                    if kind == "observer":
                        provisioner["grant_provider_observation"](admin, observer.username)
                    else:
                        provisioner["grant_folder_verifier"](admin, verifier.username)
                provisioner["grant_folder_verifier"](admin, verifier.username, check=True)
                provisioner["grant_provider_observation"](admin, observer.username, check=True)
        provision(grants=True)
        provision(grants=True)
        provision(check=True)

        claimed_role = sql.Identifier(executor.username)
        admin.execute(sql.SQL("GRANT EXECUTE ON FUNCTION koinon_adoption.claim_operation(uuid) TO {}").format(
            claimed_role
        ))
        try:
            with pytest.raises(ValueError, match="unexpected grantee"):
                provision(check=True)
        finally:
            admin.execute(sql.SQL("REVOKE EXECUTE ON FUNCTION koinon_adoption.claim_operation(uuid) FROM {}").format(
                claimed_role
            ))
        provision(check=True)

        with monkeypatch.context() as without_observer:
            without_observer.delenv("KOINON_PROVIDER_OBSERVATION_DATABASE_ROLE")
            without_observer.delenv("KOINON_PROVIDER_OBSERVATION_DATABASE_URL")
            with pytest.raises(RuntimeError, match="requires its configured login"):
                provision(check=True)
        policy = "SELECT canonical_issuer FROM koinon_adoption.identity_policy WHERE singleton"
        issuer = "https://login.example.test/realm"
        with monkeypatch.context() as policy_env:
            policy_env.setenv("KOINON_OIDC_ISSUER", issuer)
            with pytest.raises(RuntimeError, match="corporate issuer"):
                provision(check=True)
            assert admin.execute(policy).fetchone() == (None,)
            provision(grants=True)
            provision(check=True)
            assert admin.execute(policy).fetchone() == (issuer,)
            policy_env.setenv("KOINON_OIDC_ISSUER", "")
            with pytest.raises(ValueError, match="canonical OIDC issuer"):
                provision(grants=True)
            assert admin.execute(policy).fetchone() == (issuer,)
        with admin.transaction(force_rollback=True):
            admin.execute(sql.SQL("GRANT SELECT(canonical_issuer) ON koinon_adoption.identity_policy TO {}").format(
                sql.Identifier(observer.username)
            ))
            with pytest.raises(RuntimeError, match="owner-only table"):
                provisioner["provision_folder_identity_policy"](admin, disabled=False, check=True)
        with monkeypatch.context() as policy_env:
            policy_env.delenv("KOINON_OIDC_ISSUER", raising=False)
            provision(grants=True)
            assert admin.execute(policy).fetchone() == (issuer,)
            provision(grants=True, disable_folder_corporate_identity=True)
            provision(check=True, disable_folder_corporate_identity=True)
            assert admin.execute(policy).fetchone() == (None,)
        _check_observer_startup_and_stop(observer)

        for workspace in ("workspace-a", "workspace-b"):
            admin.execute(
                "INSERT INTO canon_sources(id,tenant_id,workspace_id,kind,status,content_sha256,"
                "content_bytes,n_chunks,metadata_json) VALUES (%s,'tenant',%s,'text','ingested',%s,4,1,'{}')",
                (workspace, workspace, "a" * 64),
            )
        candidate = "SELECT koinon_adoption.verifier_candidate('tenant','run','work','obs','worker',1)"
        admit = "SELECT koinon_adoption.admit('unused','work','observation','run','worker',1)"
        operation_access = {
            "KOINON_DATABASE_URL": {"start_operation", "replay_operation", "operation_status", "operation_items_page", "cancel_operation",
                                    "renew_operation", "consume_operation"},
            "KOINON_ANSWER_PUBLISHER_DATABASE_URL": {"next_operation", "enumerate_operation",
                                                     "claim_operation", "fail_operation_item"},
            "KOINON_FOLDER_VERIFIER_DATABASE_URL": {"operation_candidate", "operation_workbook",
                                                    "finish_operation_item"},
            "KOINON_PROVIDER_OBSERVATION_DATABASE_URL": {"operation_observation"},
        }
        for key, login in logins.items():
            with psycopg.connect(login.render_as_string(hide_password=False), autocommit=True) as session:
                assert session.execute("SELECT session_user,current_user").fetchone() == (
                    login.username,
                    login.username,
                )
                executable = session.execute(
                    "SELECT proname FROM pg_proc WHERE pronamespace='koinon_adoption'::regnamespace "
                    "AND proname LIKE '%operation%' AND has_function_privilege(current_user,oid,'EXECUTE')"
                ).fetchall()
                assert {name for name, in executable} == operation_access.get(key, set()), key
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    session.execute(policy)
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    session.execute("UPDATE koinon_adoption.identity_policy SET canonical_issuer=NULL")
                observe = "SELECT koinon_adoption.provider_observation('tenant','run','work','obs','worker',1)"
                if login == observer:
                    assert session.execute(observe).fetchone() == (None,)
                    for query in (
                        "SELECT secret_ciphertext FROM public.koinon_content_connections LIMIT 0",
                        "SELECT * FROM koinon_adoption.verifications LIMIT 0",
                    ):
                        with pytest.raises(psycopg.errors.InsufficientPrivilege):
                            session.execute(query)
                else:
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        session.execute(observe)
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        session.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(observer.username)))
                consume = (
                    "SELECT public.koinon_consume_folder_verification("
                    "'tenant','run','work','obs','worker',1,'metadata','digest',24)"
                )
                if key == "KOINON_ANSWER_PUBLISHER_DATABASE_URL":
                    with pytest.raises(psycopg.errors.CheckViolation, match="fresh folder verification"):
                        session.execute(consume)
                else:
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        session.execute(consume)
                epoch = "SELECT public.canon_adoption_document_epoch('tenant','workspace','source')"
                if key == "KOINON_FOLDER_VERIFIER_CANON_DATABASE_URL":
                    assert session.execute("SELECT row_security_active('canon_source_parts')").fetchone() == (
                        True,
                    )
                    assert session.execute("SELECT sha256 FROM canon_source_parts LIMIT 0").fetchall() == []
                    assert session.execute(epoch).fetchone()[0] is None
                    assert session.execute("SELECT id FROM canon_sources").fetchall() == []
                    session.execute(
                        "SELECT set_config('app.tenant_id','tenant',false),"
                        "set_config('app.workspace_id','workspace-a',false)"
                    )
                    assert session.execute("SELECT id FROM canon_sources").fetchall() == [("workspace-a",)]

                    for query in (
                        "SELECT * FROM canon_source_versions LIMIT 0",
                        "DELETE FROM canon_source_parts WHERE false",
                        "SELECT secret_ciphertext FROM koinon_content_connections LIMIT 0",
                    ):
                        with pytest.raises(psycopg.errors.InsufficientPrivilege):
                            session.execute(query)
                else:
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        session.execute(epoch)
                if key == "KOINON_FOLDER_VERIFIER_DATABASE_URL":
                    assert session.execute(candidate).fetchone() == (None,)
                    finish = (
                        "koinon_adoption.finish_verification(text,text,text,text,text,integer,"
                        "jsonb,jsonb,text,text,text,bigint)"
                    )
                    assert session.execute(
                        "SELECT has_function_privilege(current_user,%s,'EXECUTE')", (finish,)
                    ).fetchone() == (True,)
                    for query in (
                        admit,
                        "INSERT INTO koinon_adoption.verifications(id) VALUES ('unused')",
                        "SELECT secret_ciphertext FROM public.koinon_content_connections LIMIT 0",
                        "SELECT * FROM koinon_adoption.publications LIMIT 0",
                        "UPDATE koinon_adoption.verifications SET id=id WHERE false",
                        "INSERT INTO koinon_adoption.verifications(producer) VALUES ('{}')",
                        sql.SQL("SET ROLE {}").format(sql.Identifier(executor.username)),
                    ):
                        with pytest.raises(psycopg.errors.InsufficientPrivilege):
                            session.execute(query)
                else:
                    for query in (
                        candidate,
                        admit,
                        "INSERT INTO koinon_adoption.verifications(id) VALUES ('unused')",
                        sql.SQL("SET ROLE {}").format(sql.Identifier(verifier.username)),
                    ):
                        with pytest.raises(psycopg.errors.InsufficientPrivilege):
                            session.execute(query)

        signature = sql.SQL("koinon_adoption.provider_observation(text,text,text,text,text,integer)")
        for drift, expected in (
            (sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(signature, sql.Identifier(executor.username)),
             "function privilege"),
            (sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {} WITH GRANT OPTION").format(
                signature, sql.Identifier(observer.username)), "function privilege"),
            (sql.SQL("GRANT SELECT(secret_ciphertext) ON koinon_content_connections TO {}").format(
                sql.Identifier(observer.username)), "unexpected access"),
            (sql.SQL("GRANT {} TO {}").format(
                sql.Identifier(observer.username), sql.Identifier(verifier.username)), "without memberships"),
        ):
            with admin.transaction(force_rollback=True):
                admin.execute(drift)
                with pytest.raises(RuntimeError, match=expected):
                    provisioner["grant_provider_observation"](admin, observer.username, check=True)
        admin.execute(
            sql.SQL("GRANT SELECT ON canon_source_parts TO {}").format(sql.Identifier(canon_reader.username))
        )
        with pytest.raises(RuntimeError, match="column reads.*canon_source_parts"):
            provision(check=True)
        admin.execute(
            sql.SQL("REVOKE SELECT ON canon_source_parts FROM {}").format(
                sql.Identifier(canon_reader.username)
            )
        )
        provision(grants=True)
        admin.execute(
            sql.SQL("GRANT SELECT(secret_ciphertext) ON koinon_content_connections TO {}").format(
                sql.Identifier(verifier.username)
            )
        )
        with pytest.raises(RuntimeError, match="unexpected.*koinon_content_connections"):
            provision(check=True)
        admin.execute(
            sql.SQL("REVOKE SELECT(secret_ciphertext) ON koinon_content_connections FROM {}").format(
                sql.Identifier(verifier.username)
            )
        )
        admin.execute(
            sql.SQL("GRANT INSERT(work_id) ON koinon_adoption.pending_verifications TO {}").format(
                sql.Identifier(executor.username)
            )
        )
        with pytest.raises(RuntimeError, match="verification.*privilege"):
            provision(check=True)


def _check_observer_startup_and_stop(login):
    """Exercise the installed entry point against its provisioned login and systemd notify socket."""
    import base64
    import configparser
    import json
    import os
    import pwd
    import shlex
    import socket
    import subprocess
    import sys
    from tempfile import TemporaryDirectory

    unit = configparser.ConfigParser(interpolation=None)
    unit.read(ROOT / "deploy/production/koinon-provider-observer.service")
    _, *arguments = shlex.split(unit["Service"]["ExecStart"])
    this_uid = os.geteuid()
    others = {u.pw_uid: u.pw_name for u in pwd.getpwall() if u.pw_uid not in (0, this_uid)}
    worker, verifier = list(others.values())[:2]
    with TemporaryDirectory(prefix="kobs-", dir="/tmp") as folder, socket.socket(
        socket.AF_UNIX, socket.SOCK_DGRAM
    ) as notify:
        settings = Path(folder, "provider.json")
        settings.write_text(json.dumps({
            "master_key": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
            "providers": {"google_drive": {
                "client_id": "fixture", "client_secret": secrets.token_urlsafe(20),
                "redirect_uri": "https://koinon.example/callback",
            }},
        }))
        address = str(Path(folder, "notify.sock"))
        endpoint = Path(folder, "observe.sock")
        notify.bind(address)
        notify.settimeout(25)
        env = {
            "PATH": os.defpath,
            "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
            "NOTIFY_SOCKET": address,
            "KOINON_FOLDER_VERIFIER_PEER_USER": worker,
            "KOINON_FOLDER_VERIFIER_USER": verifier,
            "KOINON_PROVIDER_OBSERVATION_USER": pwd.getpwuid(this_uid).pw_name,
            "KOINON_PROVIDER_OBSERVATION_SETTINGS_FILE": str(settings),
            "KOINON_PROVIDER_OBSERVATION_DATABASE_ROLE": login.username,
            "KOINON_PROVIDER_OBSERVATION_DATABASE_URL": login.render_as_string(hide_password=False),
            "KOINON_PROVIDER_OBSERVATION_SOCKET": str(endpoint),
        }
        command = [sys.executable, *arguments]
        settings.chmod(0o644)
        rejected = subprocess.run(command, env=env, capture_output=True, timeout=25, check=False)
        assert rejected.returncode != 0 and b"private source settings file" in rejected.stderr
        assert not endpoint.exists()
        settings.chmod(0o400)
        with subprocess.Popen(command, env=env) as process:
            try:
                assert notify.recv(256) == b"READY=1"
                assert endpoint.is_socket() and endpoint.stat().st_mode & 0o777 == 0o660
            finally:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    raise
            assert process.returncode == 0
        assert not endpoint.exists()


def _qualify_linux_peers(units):
    """Run with ephemeral UIDs in a networkless container and apply the installed units' groups."""
    import json
    import os
    import signal
    import socket
    import struct
    import traceback
    from pathlib import Path

    signal.alarm(20)
    names = (
        "koinon-worker", "koinon-verifier", "koinon-provider-observer",
        "koinon-verifier-clients", "koinon-observer-clients", "koinon", "koinon-paused-verifier-clients",
    )
    ids = {name: 20000 + i for i, name in enumerate(names)}
    worker, verifier, observer, api, api_directory = units
    secret = Path("/run/observation.json")
    secret.write_text("fixture")
    os.chown(secret, 0, ids["koinon-provider-observer"])
    secret.chmod(0o440)

    def uid(unit):
        return ids[unit["user"]]

    def assume(unit):
        os.setgroups([ids[g] for g in unit.get("supplementarygroups", "").split()])
        os.setgid(ids[unit["group"]])
        os.setuid(uid(unit))
        assert os.access(secret, os.R_OK) == (unit is observer)

    def peer(connection):
        cred = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        return struct.unpack("3i", cred)[1]

    def start_listener(server, client, filename, directory_rule=None):
        if directory_rule is None:
            directory = Path("/run", server["runtimedirectory"])
            mode, owner, group = server["runtimedirectorymode"], server["user"], server["group"]
        else:
            kind, path, mode, owner, group, age = directory_rule
            assert kind == "d" and age == "-"
            directory = Path(path)
        directory.mkdir()
        os.chown(directory, ids[owner], ids[group])
        directory.chmod(int(mode, 8))
        path = str(directory / filename)
        read_fd, write_fd = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(read_fd)
                assume(server)
                with socket.socket(socket.AF_UNIX) as listener:
                    listener.bind(path)
                    os.chmod(path, 0o660)
                    listener.listen()
                    os.write(write_fd, b"R")
                    with listener.accept()[0] as connection:
                        assert peer(connection) == uid(client)
                        connection.sendall(b"accepted")
            except (AssertionError, OSError, ValueError):
                traceback.print_exc()
                os._exit(1)
            os._exit(0)
        os.close(write_fd)
        with os.fdopen(read_fd, "rb") as ready:
            assert ready.read(1) == b"R"
        return pid, path

    observer_pid, observer_path = start_listener(observer, verifier, "observe.sock")
    verifier_pid, verifier_path = start_listener(verifier, worker, "verify.sock")
    paused_pid, paused_path = start_listener(verifier, api, "verify.sock", api_directory)
    assert Path(api["readonlypaths"]) == Path(paused_path).parent
    for caller, server, path, forbidden in (
        (worker, verifier, verifier_path, (observer_path, paused_path)),
        (verifier, observer, observer_path, ()),
        (api, verifier, paused_path, (observer_path, verifier_path)),
    ):
        pid = os.fork()
        if pid == 0:
            try:
                assume(caller)
                if caller is api:
                    assert os.stat(paused_path).st_gid == ids[api_directory[4]]
                for forbidden_path in forbidden:
                    with socket.socket(socket.AF_UNIX) as denied:
                        try:
                            denied.connect(forbidden_path)
                        except PermissionError:
                            pass
                        else:
                            raise AssertionError(f"Unexpected access to {forbidden_path}")
                with socket.socket(socket.AF_UNIX) as client:
                    client.connect(path)
                    assert peer(client) == uid(server)
                    assert client.recv(8) == b"accepted"
            except (AssertionError, OSError, ValueError):
                traceback.print_exc()
                os._exit(1)
            os._exit(0)
        assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
    for pid in (verifier_pid, observer_pid, paused_pid):
        assert os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) == 0
    print(json.dumps({"verified": 3}))


def test_deployed_service_users_can_reach_only_their_private_unix_peer():
    import configparser
    import inspect
    import json
    import os
    import subprocess

    if os.environ.get("KOINON_WORKER_LOAD_STUDY") != "1":
        pytest.skip("Use the private Linux Docker worker qualification")
    units = []
    for name in ("folder-verifier-worker.conf", "folder-verifier.service", "koinon-provider-observer.service"):
        parser = configparser.ConfigParser(strict=False, interpolation=None)
        parser.read(ROOT / "deploy/production" / name)
        units.append(dict(parser["Service"]))
    api = configparser.ConfigParser(strict=False, interpolation=None)
    api.read([ROOT / "deploy/production/backend.service", ROOT / "deploy/production/folder-verifier-api.conf"])
    units.append(dict(api["Service"]))
    tmpfiles = (ROOT / "deploy/production/folder-verifier-tmpfiles.conf").read_text().splitlines()
    units.append(next(line.split() for line in tmpfiles if line.startswith("d ")))
    probe = inspect.getsource(_qualify_linux_peers) + "\n_qualify_linux_peers(" + repr(units) + ")"
    result = subprocess.run(
        ["docker", "run", "--rm", "-i", "--read-only", "--network", "none", "--tmpfs", "/run:mode=0755",
         "--cap-drop=ALL", "--cap-add=CHOWN", "--cap-add=FOWNER", "--cap-add=FSETID", "--cap-add=SETUID", "--cap-add=SETGID",
         "--security-opt=no-new-privileges", "--pids-limit=16",
         "python@sha256:cc55e4ded9c95f6ce2133b3d096db43f214d280c2a8af65d83e246c8fa7d168c",
         "python", "-I", "-S", "-"],
        input=probe, text=True, capture_output=True, timeout=180, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"verified": 3}
