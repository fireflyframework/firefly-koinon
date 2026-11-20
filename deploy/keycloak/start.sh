#!/bin/sh
# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
set -eu
KC_DB_PASSWORD="$(cat /run/secrets/keycloak_database_password)"
: "${KC_DB_PASSWORD:?Empty credential for KC_DB_PASSWORD}"
export KC_DB_PASSWORD
KC_BOOTSTRAP_ADMIN_PASSWORD="$(cat /run/secrets/keycloak_admin_password)"
: "${KC_BOOTSTRAP_ADMIN_PASSWORD:?Empty credential for KC_BOOTSTRAP_ADMIN_PASSWORD}"
export KC_BOOTSTRAP_ADMIN_PASSWORD
KOINON_DEMO_PASSWORD="$(cat /run/secrets/demo_password)"
: "${KOINON_DEMO_PASSWORD:?Empty credential for KOINON_DEMO_PASSWORD}"
export KOINON_DEMO_PASSWORD
KOINON_OIDC_CLIENT_SECRET="$(cat /run/secrets/oidc_client_secret)"
: "${KOINON_OIDC_CLIENT_SECRET:?Empty credential for KOINON_OIDC_CLIENT_SECRET}"
export KOINON_OIDC_CLIENT_SECRET
exec /opt/keycloak/bin/kc.sh start-dev --import-realm
