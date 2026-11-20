# Deploy and recover a collection-scoped Chroma service

Use the two images from the same approved Linux platform candidate. Run these commands from the repository root on the Docker host. The service exposes one authenticated TLS port on loopback. Koinon's Canon adapter connects through that port and checks the expected collection UUID, schema digest, and embedding dimension.

## Qualify images

Set `DOCKER_CONTEXT` to the desired daemon and `KOINON_CHROMA_TEST_PYTHON` to the Python interpreter with the locked Canon development dependencies. Install Docker Buildx, Compose, OpenSSL, Syft, and Trivy. Run one command per platform with a new output directory.

```sh
python3 deploy/chroma/qualify.py --platform linux/arm64 --output "$ARM64_EVIDENCE"
python3 deploy/chroma/qualify.py --platform linux/amd64 --output "$AMD64_EVIDENCE"
```

The qualifier builds and saves each image, inventories the archive, scans its operating-system packages and scans the Rust lockfile. The native build uses Chroma 1.5.9, the reviewed Rand lock updates, LRU and GCC header backports, and the SQLite 3.54.1 amalgamation. The compiler runs on the builder CPU and uses the signed Debian cross compiler and matching patched target headers when the platforms differ. The build evidence records the SQLite source ID found in the native archive and final executable, hashes both SQLite and HNSW archives, and records the linker dependencies and Cargo compiler inventory. The source lock also includes workspace dependencies outside the compiled CLI. Retain the scanner findings and review them for the identified image and platform. Preserve the release approval and applicable source and distribution notices with the promoted artifacts.

The qualifier creates private project networks, fresh TLS credentials, and disposable volumes. It writes six JUnit results, a comparison of the source and daemon architectures, resource limits, cgroup peak memory, measured filesystem capacity, backup hash, and local webhook receipts. An emulated run exercises that binary. Each release still needs the native run, security review, and deployment-target acceptance recorded by the release workflow.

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

5. Configure the Canon client with the TLS endpoint, bearer token, CA, collection name, UUID, dimension, profile digest, default tenant, and default database. Run authenticated readiness and scoped writes on the target before allowing traffic. The backend has no host port or external network. The ingress forwards only the lookup and the collection's upsert, query, and delete routes.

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

Run authenticated readiness and compare the same scoped records, UUID and profile. Resume traffic after they match. If verification fails, stop the replacement backend, switch the external data volume back to the original and restart its matching image pair. Use a same-version backup when reverting images across a storage-format change.

See also [production qualification](../../docs/operations/qualification.md).
