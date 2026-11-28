#!/usr/bin/env bash
# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
# Run from backend on a non-root Linux Docker runner. Pass the command to qualify as arguments.
set +x
set -euo pipefail
if [[ "$(uname -s)" != Linux || "$(id -u)" == 0 || "$#" == 0 ]]; then
  echo "Usage: run-bulk-private-linux.sh COMMAND [ARG...] on a non-root Linux Docker runner" >&2
  exit 2
fi
umask 077
sock=$(mktemp -d /tmp/koinon-bulk-pg-XXXXXX)
pg=
az=
cleanup() {
  local result=$? container
  for container in "$az" "$pg"; do
    if [[ -n "$container" ]] && ! docker rm -fv "$container" >/dev/null; then
      result=1
    fi
  done
  rm -f "$sock/blob.json" "$sock/.s.PGSQL.5432" "$sock/.s.PGSQL.5432.lock" || result=1
  rmdir "$sock" || result=1
  exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
pg=$(docker run -d --network none --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$sock,dst=/tmp/bulk-socket" \
  --tmpfs "/var/run/postgresql:rw,uid=$(id -u),gid=$(id -g),mode=0700" \
  --tmpfs "/pgdata:rw,uid=$(id -u),gid=$(id -g),mode=0700,size=2g" \
  -e PGDATA=/pgdata -e POSTGRES_HOST_AUTH_METHOD=trust \
  pgvector/pgvector@sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd \
  postgres -c listen_addresses= -c unix_socket_directories=/var/run/postgresql,/tmp/bulk-socket -c unix_socket_permissions=0700)
ready=0
for _ in {1..60}; do
  if [[ "$(docker inspect -f '{{.State.Running}}' "$pg")" != true ]]; then break; fi
  if docker exec "$pg" sh -c 'test "$(cat /proc/1/comm)" = postgres && pg_isready -q -U postgres -h /var/run/postgresql'; then
    ready=1; break
  fi
  sleep 1
done
if [[ "$ready" != 1 ]]; then docker logs "$pg"; exit 1; fi
export KOINON_TEST_BULK_POSTGRES_URL="postgresql+asyncpg://postgres@/postgres?host=$sock&port=5432"
export KOINON_TEST_BULK_AZURITE_JSON="$sock/blob.json"
AZURITE_ACCOUNTS="koinonqa:$(openssl rand -base64 32)"
export AZURITE_ACCOUNTS
az=$(docker run -d -e AZURITE_ACCOUNTS -p 127.0.0.1::10000 \
  mcr.microsoft.com/azure-storage/azurite@sha256:647c63a91102a9d8e8000aab803436e1fc85fbb285e7ce830a82ee5d6661cf37 \
  azurite-blob --blobHost 0.0.0.0 --skipApiVersionCheck --disableTelemetry)
endpoint="http://$(docker port "$az" 10000/tcp)/koinonqa"
python3 - "$endpoint" <<'PY'
import json, os, sys
from pathlib import Path
from urllib.parse import urlsplit
endpoint = sys.argv[1]
assert urlsplit(endpoint).hostname == "127.0.0.1"
account, key = os.environ["AZURITE_ACCOUNTS"].split(":", 1)
Path(os.environ["KOINON_TEST_BULK_AZURITE_JSON"]).write_text(json.dumps({
    "endpoint": endpoint, "connection_string": (
        f"DefaultEndpointsProtocol=http;AccountName={account};AccountKey={key};BlobEndpoint={endpoint};"
    )
}))
PY
unset AZURITE_ACCOUNTS
if ! curl --silent --connect-timeout 2 --max-time 3 --retry 10 --retry-all-errors \
    --retry-delay 1 --retry-max-time 20 --output /dev/null "$endpoint"; then
  echo "The loopback Blob emulator did not become ready" >&2
  exit 1
fi
"$@"
