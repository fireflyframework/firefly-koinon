# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Expose the reusable HTTP fixture through pytest's directory-scoped discovery."""

from tests.web.http_fixtures import ISSUER as ISSUER
from tests.web.http_fixtures import KEY as KEY
from tests.web.http_fixtures import bearer as bearer
from tests.web.http_fixtures import client as client
from tests.web.http_fixtures import postgres_primary as postgres_primary
