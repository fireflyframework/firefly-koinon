#!/usr/bin/env python
# Copyright 2024-2026 Firefly Software Foundation
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Refresh the standalone SDK generator input with `task openapi-snapshot`.

The served OpenAPI document includes the server's header, security and SSE
contracts. Clear its cache and project that fresh document into the names and
signatures of the published SDKs. If a compatibility rule fails, inspect its
JSON pointer and review the v1 manifest before regenerating.
"""

from __future__ import annotations

import json
from pathlib import Path

from sdk_contract_compat import project_sdk_contract

from flyquery.main import app


def main() -> None:
    app.openapi_schema = None
    spec = project_sdk_contract(app.openapi())
    target = Path(__file__).resolve().parents[1] / "openapi.json"
    target.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {target} ({target.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
