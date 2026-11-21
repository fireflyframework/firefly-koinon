# Deploy and recover a collection-scoped Chroma service

Use the two images from the same approved Linux platform candidate. Run these commands from the repository root on the Docker host. The service exposes one authenticated TLS port on loopback. Koinon's Canon adapter connects through that port and checks the expected collection UUID, schema digest, and embedding dimension.

## Qualify images

Use the native Linux Docker host for each supported architecture. Install Docker Buildx, Compose, OpenSSL, Syft, Trivy, and uv. Set `DOCKER_CONTEXT` to the target daemon. Start an owned PostgreSQL 17 service with pgvector available. Set `KOINON_CONTENT_SOURCES_TEST_PG_URL` to its `postgres` maintenance database on a loopback port with permission to create disposable test databases and roles. Docker must also be able to run the versioned MinIO test service for the mixed-folder journey.

From the repository root, install the locked backend test environment and run the qualifier with a new output directory on each host.

```sh
uv sync --project backend --locked --extra dev --group minio-tests
export KOINON_CHROMA_TEST_PYTHON="$PWD/backend/.venv/bin/python"
python3 deploy/chroma/qualify.py --platform linux/arm64 --output "$ARM64_EVIDENCE"
python3 deploy/chroma/qualify.py --platform linux/amd64 --output "$AMD64_EVIDENCE"
```

The qualifier builds and saves each image, inventories the archive, scans its operating-system packages and scans the Rust lockfile. The native build uses Chroma 1.5.9, the reviewed Rand lock updates, LRU and GCC header backports, and the SQLite 3.54.1 amalgamation. The compiler runs on the builder CPU and uses the signed Debian cross compiler and matching patched target headers when the platforms differ. The build evidence records the SQLite source ID found in the native archive and final executable, hashes both SQLite and HNSW archives, and records the linker dependencies and Cargo compiler inventory. The source lock also includes workspace dependencies outside the compiled CLI. Retain the scanner findings and review them for the identified image and platform. Preserve the release approval and applicable source and distribution notices with the promoted artifacts.

The qualifier creates private project networks, fresh TLS credentials, and disposable volumes. It writes JUnit reports for adapter and recovery checks and for the product journeys, including deletion, retirement of a historical orphan, and mixed-folder replacement. It also records a comparison of the source and daemon architectures, resource limits, cgroup peak memory, measured filesystem capacity, backup hash, and local webhook receipts. An emulated run exercises that binary. Each release still needs the native run, security review, and deployment-target acceptance recorded by the release workflow.

## Start a new deployment

1. Load the approved platform archives with `docker image load -i chroma.tar` and `docker image load -i ingress.tar`, or pull the approved registry digests for that platform. Verify the images against the release manifest. If the loaded archives are untagged, give each verified local image a tag containing its digest using `docker image tag`. Compose uses only images already present on the selected daemon. Export the following variables in the service environment. Use immutable approved image references, a dedicated Docker project name, the platform of the host, and a fixed unused loopback port.

   ```sh
   export COMPOSE_PROJECT_NAME=koinon-chroma
   export CHROMA_PLATFORM=linux/amd64
   export CHROMA_IMAGE="$APPROVED_CHROMA_IMAGE"
   export CHROMA_INGRESS_IMAGE="$APPROVED_INGRESS_IMAGE"
   export CHROMA_PORT=8443
   export CHROMA_DATA_VOLUME=koinon-chroma-data
   export CHROMA_CONFIG_VOLUME=koinon-chroma-config
   export CHROMA_TLS_VOLUME=koinon-chroma-ingress-secrets
   export CHROMA_DISK_LIMIT="$APPROVED_CAPACITY_BYTES"
   export CHROMA_MIN_FREE="$REQUIRED_FREE_BYTES"
   ```

2. Provision a dedicated, capacity-limited filesystem on the Docker daemon host. Set its data directory owner to UID/GID 65534 and verify the filesystem covers the intended mount point. Size it from the target's collection growth, compaction headroom, and retention requirements. Bind that directory as an external Docker volume. The provisioner checks the actual mounted capacity and free bytes against the configured thresholds before it admits writes.

   ```sh
   mountpoint "$CHROMA_DATA_MOUNT"
   df -Pk "$CHROMA_DATA_MOUNT"
   docker volume create --driver local --opt type=none --opt o=bind \
     --opt "device=$CHROMA_DATA_MOUNT" "$CHROMA_DATA_VOLUME"
   docker volume create "$CHROMA_CONFIG_VOLUME"
   docker volume create "$CHROMA_TLS_VOLUME"
   ```

3. Use the Canon Python environment to provision a new collection. Choose the dimension of your configured embedding provider. Keep the printed UUID, dimension, and profile digest in the app's deployment configuration. An existing collection with the same name causes provisioning to fail. For a restored collection, use its previously recorded identity and profile.

   ```sh
   "$KOINON_CHROMA_TEST_PYTHON" deploy/chroma/provision.py \
     --collection "$CHROMA_COLLECTION" --dimension "$CHROMA_DIMENSION"
   ```

4. Supply a 256-bit lowercase hex bearer token from a private file, the server certificate, its key, and its trust root. The certificate needs a `localhost` DNS SAN for the in-container probe and the name used by the client. Keep host credential files private. The credential volume is readable by the ingress process and accessible to Docker administrators.

   ```sh
   python3 deploy/chroma/deployment.py --image "$CHROMA_INGRESS_IMAGE" \
     --config-volume "$CHROMA_CONFIG_VOLUME" --tls-volume "$CHROMA_TLS_VOLUME" \
     --collection "$CHROMA_COLLECTION" --identity "$CHROMA_COLLECTION_UUID" \
     --token "$CHROMA_TOKEN_FILE" --certificate "$CHROMA_CERT_FILE" \
     --key "$CHROMA_KEY_FILE" --ca "$CHROMA_CA_FILE"
   docker compose -f deploy/chroma/compose.yaml up -d --wait
   ```

5. Configure the Canon client with the TLS endpoint, bearer token, CA, collection name, UUID, dimension, profile digest, default tenant, and default database. Run authenticated readiness and scoped writes on the target. For the retained document search projection, complete the workspace bootstrap below before allowing traffic. The backend has no host port or external network. The ingress allows the named collection lookup and POST requests to the pinned collection UUID for add, get, upsert, query, and delete. Generation publication uses add to insert missing rows and get to verify the exact stored contents.

## Bootstrap or recover document search

For mixed-folder publication, Canon keeps its authoritative vectors in PostgreSQL and serves dense search from a verified Chroma generation. Configure `FLYCANON_VECTOR_STORE=pgvector` and `FLYCANON_SEARCH_PROJECTION=chroma`. Apply the Canon migrations through `0033_deleted_projection` and provision the Canon runtime's scoped journal functions with `deploy/provision_roles.py --grant --chroma-projection` as part of normal role provisioning.

Use the migration owner's database credentials in `KOINON_PROJECTION_OPERATOR_DSN` for the following commands. Keep these credentials separate from the app. Supply a private Chroma adapter JSON descriptor through `CHROMA_ADAPTER_CONFIG`. It contains `endpoint`, `token_file`, `ca_file`, `tenant`, `database`, `collection_name`, `collection_id`, `dimension`, and `profile_sha256` from the approved deployment. The tool verifies the collection through the same pinned TLS adapter as the app.

1. Drain all readers, acknowledgements, publishers, recovery jobs, and other Chroma writers using the affected deployment. Keep the app isolated during any SQL or volume replacement. Restoring SQL can bring back an earlier enabled route, or a database that predates route enrollment. Physical restores require exclusive control of both the app and projection ingress until cutover.
2. Reserve a fresh deployment revision in durable configuration outside both backups. Choose 2 for a new installation, or at least two higher than the highest issued revision across every affected workspace and retained backup. Generate a new epoch file at an unused path in that configuration store. The command creates a fresh UUID even if the restored Chroma collection has its previous UUID. Reuse this file only to finish the same recovery attempt. Record the highest issued revision even if recovery fails.

   ```sh
   "$KOINON_CHROMA_TEST_PYTHON" deploy/chroma/projection_recovery.py new-epoch \
     --config "$CHROMA_ADAPTER_CONFIG" --revision "$NEW_REVISION" --epoch "$NEW_EPOCH_FILE"
   ```

3. Run `disable` for **every** tenant and workspace assigned to this deployment. Use the same epoch file for the full set. Each call reserves a revision with the route closed and invalidates outstanding query leases. For first-time bootstrap, create the workspace first. After restoring SQL, repeat this step on the restored primary before allowing the app to reconnect. It works while Chroma is offline.

   ```sh
   "$KOINON_CHROMA_TEST_PYTHON" deploy/chroma/projection_recovery.py disable \
     --tenant "$TENANT" --workspace "$WORKSPACE" --epoch "$NEW_EPOCH_FILE"
   ```

4. Complete the physical restore if required. Fix the collection UUID, profile, and dimensions in the descriptor to the approved restored deployment. Keep data mutation and administrative API access exclusive to recovery. Reconcile each enrolled workspace.

   ```sh
   "$KOINON_CHROMA_TEST_PYTHON" deploy/chroma/projection_recovery.py reconcile \
     --config "$CHROMA_ADAPTER_CONFIG" --tenant "$TENANT" --workspace "$WORKSPACE" \
     --epoch "$NEW_EPOCH_FILE"
   ```

   The command stages the ordered retained vectors and verifies the stored rows. It checks every published source in the workspace, including older sources that have chunks. A source without its exact retained manifest and native promotion blocks cutover. An empty workspace can bootstrap. A workspace with historical publications needs their exact publication evidence before it can enable. The final SQL transaction rechecks the inventory and promotion witnesses, archives prior generations, fences outstanding workers, and enables the route. It briefly holds shared locks on the Canon source and head tables, which can delay writes in other workspaces. No network calls occur while those locks are held.

5. Confirm an exit status of zero and the expected `published_sources`, `prepared_operations`, and `enabled: true` for each workspace. Store these counts, the epoch, collection profile, time, and operator identity in the recovery log. Page the operator on a failed command or missing completion. Set `FLYCANON_CHROMA_ROUTE_REVISION` and `FLYCANON_CHROMA_COLLECTION_INCARNATION` on every Canon reader and worker from the epoch file's `revision` and `incarnation`. Restart them with the new configuration. Confirm an authorized search against a known current document and confirm its folder status before reopening traffic.

Exact verification can detect missing or corrupt content in a currently published generation. The runtime then closes search and acknowledgement for that source. Its original verification time, invalidation time, and payload remain available to recovery. Investigate the writer or volume change, establish exclusive access, and run the same fresh-epoch procedure to repair it. Queries restricted to unaffected sources can continue until the operator closes the workspace.

If interrupted before enable, rerun `reconcile` with the same epoch file while the scoped route remains closed. The deterministic replacement IDs let it complete partial writes and verify them again. If the connection dropped during the final commit, check the workspace row in `canon_revision.projection_routes` on the primary. Confirm that `enabled`, `route_revision`, and `collection_incarnation` match the intended deployment before reopening traffic. A mismatch, missing native proof, or competing recovery returns a nonzero exit. Keep traffic drained, restore the correct authoritative evidence or resolve the reported conflict, and repeat verification. To roll back to a previous volume or image, drain again, allocate a fresh external epoch, run `disable`, restore the matching image and volume, and reconcile. Retain the source backup, SQL journal, and recovery history under the deployment's retention policy.

## Retire a superseded or deleted source generation

Every generation starts on hold. Keep it on hold while it is needed for recovery, replay, or a retention obligation. To release a specific generation, obtain its UUID, the current deployment epoch, and the approved retention end time with an explicit time zone. Retirement removes its derived records from Chroma. The original file version and the SQL publication history remain available under their respective retention policies.

Deleting a source makes its last published generation eligible for explicit retirement. The same retention period and reader and replay holds apply. For a source deleted before the upgrade, identify the old generation by its UUID and use the same release procedure. If the source ID has since been reused, verify the UUID against the original publication history.

For automated retirement, use a dedicated database role with `USAGE` on `canon_revision` and `EXECUTE` on the following five functions. Run the grants as the migration owner, substituting the deployment's maintenance role for `chroma_retention_operator`. Keep that role separate from the Canon runtime credentials.

```sql
GRANT USAGE ON SCHEMA canon_revision TO chroma_retention_operator;
GRANT EXECUTE ON FUNCTION
  canon_revision.release_projection_retention(text,text,uuid,bigint,text,uuid,timestamptz),
  canon_revision.hold_projection_retention(text,text,uuid),
  canon_revision.claim_projection_retirement(text,text,uuid,bigint,text,uuid),
  canon_revision.open_projection_retirement(text,text,uuid,bigint,text,uuid,bigint),
  canon_revision.finish_projection_retirement(text,text,uuid,bigint,text,uuid,bigint)
TO chroma_retention_operator;
```

1. Set `KOINON_PROJECTION_OPERATOR_DSN` to the maintenance role's connection. Schedule the approved release.

   ```sh
   "$KOINON_CHROMA_TEST_PYTHON" deploy/chroma/projection_retirement.py release \
     --tenant "$TENANT" --workspace "$WORKSPACE" --generation "$GENERATION" \
     --epoch "$EPOCH_FILE" --release-after "$RETENTION_END"
   ```

2. To cancel a scheduled release before collection claims it, run the same command with `hold` and omit `--release-after`.
3. After the approved time, run the same command with `collect`, replacing `--release-after "$RETENTION_END"` with `--config "$CHROMA_ADAPTER_CONFIG"`. The claim is irreversible. Active readers, current generations, pending replay, and stale deployment epochs prevent collection. Exit status 2 means the operation made no change. After an interrupted collection, retry with the same arguments after the two-minute lease expires. A successful collection verifies that the exact generation has disappeared before it records completion.

## Monitor the service

Install the supplied systemd timer on the Docker host. It expects the checkout under `/opt/koinon` and reads the project, Docker, threshold, and webhook settings from `/etc/koinon/chroma.env`. Keep that file private. Use these commands to enable the timer and run the first check.

```sh
sudo install -m 0644 deploy/chroma/koinon-chroma-monitor.service \
  deploy/chroma/koinon-chroma-monitor.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now koinon-chroma-monitor.timer
sudo systemctl start koinon-chroma-monitor.service
sudo journalctl -u koinon-chroma-monitor.service -n 5
```

For another scheduler, run the following command every minute with the same project and Docker environment. Set thresholds in bytes for the chosen filesystem. Store the HTTPS alert receiver URL in a private file. Retain the command's structured output in the host logs and monitor its own exit status. Exit code 1 with an alert payload means the probe detected an outage or storage issue. A receiver failure also exits nonzero. Use the deployment's separate host monitor to detect loss of the scheduler or Docker host.

```sh
python3 deploy/chroma/monitor.py --webhook-file "$CHROMA_WEBHOOK_FILE" \
  --maximum-capacity-bytes "$CHROMA_DISK_LIMIT" --minimum-free-bytes "$CHROMA_MIN_FREE"
```

To measure the candidate workload, run `workload.py` from the Canon environment with the private adapter descriptor, a record count, a query count, and a batch size. It writes synthetic vectors into a unique namespace, verifies returned results, and deletes its rows. The result contains the number of rows, their embedding dimension, completed operations, and elapsed time by operation. The qualifier runs 64 rows at dimension 2 with four 16-row upserts, 32 queries, and four batch deletes. Record the production request mix and disk growth separately.

The probe checks the authenticated collection through TLS and measures free and total bytes on the backend data filesystem. Server and ingress run as UID 65534, drop all capabilities, and have read-only roots. The server limits are 1 CPU, 768 MiB, and 128 processes. The ingress limits are 0.25 CPU, 64 MiB, and 32 processes. Verify peak memory, disk headroom, and latency under the intended request mix. To verify alert routing without filling the disk, temporarily run the probe with a free-space threshold between the current free bytes and the maximum bytes. Confirm receipt at the configured destination.

## Back up, restore, and roll back

Drain writers and suspend deployment automation for the operation. Record the collection identity, expected profile, image digests, and scoped record checks before stopping the backend. The archive can contain customer data. Store it with authenticated access, encryption, and a separately trusted digest.

```sh
docker compose -f deploy/chroma/compose.yaml stop chroma
python3 deploy/chroma/recovery.py backup --image "$CHROMA_IMAGE" \
  --volume "$CHROMA_DATA_VOLUME" --archive "$BACKUP_PATH"
```

Record the printed SHA-256 with the backup. Bring the original service back with `docker compose -f deploy/chroma/compose.yaml up -d --wait` when the backup is the only task. For a restore, create a separate empty external volume on another capacity-limited filesystem using the same ownership and mount settings as the source. Keep the old volume for rollback.

```sh
python3 deploy/chroma/recovery.py restore --image "$CHROMA_IMAGE" \
  --volume "$RESTORED_VOLUME" --archive "$BACKUP_PATH" --sha256 "$BACKUP_SHA256"
export CHROMA_DATA_VOLUME="$RESTORED_VOLUME"
docker compose -f deploy/chroma/compose.yaml up -d --wait
```

Run authenticated readiness and compare the recorded identity and profile. For deployed document search, complete the recovery procedure above for all enrolled workspaces before resuming traffic. If verification fails, stop the replacement backend, switch the external data volume back to the original and restart its matching image pair. Use a same-version backup when reverting images across a storage-format change.

See also [production qualification](../../docs/operations/qualification.md).
