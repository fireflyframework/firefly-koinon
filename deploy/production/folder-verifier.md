# Install retained folder verification

Install both services on each Linux host that runs a source worker or an API that upgrades paused folders. The source worker asks the verifier about one item in its current job. The verifier checks the retained object and the published document or workbook manifest, and asks the observer to read the current provider version. Each service authenticates both ends of its local Unix socket by user ID. A provider error or unavailable observer prevents reuse.

## Provision the identities

Create distinct system users with same-name primary groups for `koinon-worker`, `koinon-verifier` and `koinon-provider-observer`. Keep the API under its existing `koinon` identity. Create the service groups `koinon-verifier-clients`, `koinon-paused-verifier-clients` and `koinon-observer-clients`. The units assign the service groups at startup. Give the worker access to its own data and scratch directories.

| Process | Socket it may call | Private configuration |
| --- | --- | --- |
| API | Paused folder verifier | API environment |
| Source worker | Worker verifier | Worker environment |
| Folder verifier | Provider observer | Verifier and Canon reader database logins, read identity for the retained object prefix |
| Provider observer | Google Drive or Microsoft Graph over HTTPS | Observer database login, credential decryption key, and provider registrations |

Create three distinct database logins in the deployment secret manager. Supply their URL and role pairs to the provisioning job using `KOINON_FOLDER_VERIFIER_DATABASE_*`, `KOINON_FOLDER_VERIFIER_CANON_DATABASE_*` and `KOINON_PROVIDER_OBSERVATION_DATABASE_*`. The suffixes are `URL` and `ROLE`. Run the ordinary role creation, apply the schema migrations, then run `deploy/provision_roles.py --grant` followed by `--check` using the same configuration. The observer reads the provider scope for an admitted job or a paused folder check. The verifier reads the candidate and records its result. The API opens a challenge for a validated folder selection and consumes the completed checks when committing the review. Applying the review requires a fresh challenge. The publishing supervisor consumes verification for active jobs.

When corporate identity mappings authorize folder reuse, supply the same `KOINON_OIDC_ISSUER` as the API during the grant and check commands. The migration owner pins this exact issuer in a private policy table. Omitting the variable preserves its existing value. To turn off corporate authorization for folder reuse, pass `--disable-folder-corporate-identity` to both commands. Direct workspace writers can still qualify through their membership.

## Configure and start the hosts

1. Install the verifier settings from `folder-verifier.env.example` as `/etc/koinon/folder-verifier.env`, owned by root with mode 0600. Include the versioned object-store read identity. Set `KOINON_FOLDER_VERIFIER_PEER_USER` to the source worker's Unix user.
2. Install `/etc/koinon/provider-observer.env` as root with mode 0600. Set `KOINON_PROVIDER_OBSERVATION_DATABASE_URL` and `KOINON_PROVIDER_OBSERVATION_DATABASE_ROLE` to the observer credentials. Set `KOINON_PROVIDER_OBSERVATION_SETTINGS_FILE` to an absolute path such as `/etc/koinon/provider-observer.json`. Supply the contents from the deployment secret manager. Compatible permissions are 0400 owned by the observer or 0440 owned by root with group `koinon-provider-observer`. Give that private group solely to the observer. The `koinon-observer-clients` group grants socket access only.
3. The JSON file uses the existing content source settings. Supply the deployment's base64-encoded 32-byte `master_key`, the current `providers` registrations, and any custom Microsoft download hosts and transport timeout settings used by the source integration. Keep provider secrets, tokens and this file out of the verifier and worker environments. If you customize account names or socket paths, set `KOINON_PROVIDER_OBSERVATION_USER`, `KOINON_FOLDER_VERIFIER_USER`, `KOINON_FOLDER_VERIFIER_PEER_USER` and `KOINON_PROVIDER_OBSERVATION_SOCKET` consistently in both service environments and update matching systemd settings.
4. Install `koinon-provider-observer.service` and `folder-verifier.service` under `/etc/systemd/system/`. Install `folder-verifier-worker.conf` as `/etc/systemd/system/conversation-worker.service.d/folder-verifier.conf`. Install `folder-verifier-tmpfiles.conf` as `/etc/tmpfiles.d/koinon-folder-verifier.conf`. On API hosts install `folder-verifier-api.conf` as `/etc/systemd/system/backend.service.d/folder-verifier.conf`. The setgid directory gives new sockets the API client group and allows only the verifier to replace them. Set `KOINON_PAUSED_FOLDER_VERIFIER_PEER_USER` to the account in `backend.service`. Run the following after distributing secrets and enabling network access to the configured providers, object storage, and database.

```sh
systemd-tmpfiles --create /etc/tmpfiles.d/koinon-folder-verifier.conf
systemctl daemon-reload
systemctl enable --now koinon-provider-observer.service folder-verifier.service
systemctl restart conversation-worker.service backend.service
systemctl is-active koinon-provider-observer.service folder-verifier.service conversation-worker.service
stat -c '%U %G %a %n' /run/koinon-provider-observer/observe.sock /run/koinon-folder-verifier/verify.sock /run/koinon-paused-folder-verifier/verify.sock
```

All three sockets must be mode 660. Expect the observer socket to be owned by `koinon-provider-observer:koinon-observer-clients`, the worker socket by `koinon-verifier:koinon-verifier-clients` and the API socket by `koinon-verifier:koinon-paused-verifier-clients`. Check mode 750 on the observer and worker directories and 2750 on the API socket directory. Systemd receives readiness after the service opens its listener and completes its startup checks. The first real retained-document sync also exercises provider permissions and outbound connectivity. Follow its per-file result in sync history.

Alert on an inactive or repeatedly restarting unit, a missing configured socket, or repeated verification failures in sync history. Record service state, times, and counts in alerts. Keep descriptors, credentials, provider payloads and file contents out of journal entries and alert messages.

## Qualify the worker socket transport on Linux

Use a disposable Linux environment with Python 3.13, the installed backend and its dev extra, and the accounts listed in “Provision the identities”. Make the checkout and Python installation readable by all three service users. Run the following from the checkout root as the container's root user. Only the test supervisor needs permission to set user and group IDs and change ownership and modes on its temporary directories. The worker, verifier and observer run under the identities in the shipped units.

```sh
KOINON_LINUX_FOLDER_TRANSPORT=1 backend/.venv/bin/python -m pytest -q deploy/tests/test_folder_verifier_linux.py
```

A pass confirms that an adoption request returns `settled` and a leased operation returns `verified` through the configured worker clients. An incorrect configured verifier user returns `unavailable`. The verifier forwards both identities to the observer through its configured client. The observer checks the exact requests it received. Both listeners use Linux peer credentials and remove their socket files on shutdown. The check runs offline with fixture verification and provider responses. Database receipts, retained object reads, live provider access, and systemd startup require their own checks.

## Withdraw the services

Drain the source worker, then stop it. Turn off both services in dependency order.

```sh
systemctl disable --now folder-verifier.service
systemctl disable --now koinon-provider-observer.service
```

Remove the worker and API drop-ins, the tmpfiles rule and both installed units, reload systemd, restore the worker identity's original directory access and restart the worker. Restart the API after reloading systemd. Confirm that the observer and both verifier sockets disappeared. Revoke the three database logins and the verifier's object-store read identity, and withdraw the two private service environments and the observer settings file. Keep the source deployment's existing encryption key, retained objects and forward-only database migrations in place.
