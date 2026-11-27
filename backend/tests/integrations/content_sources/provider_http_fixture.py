# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
"""Read-only, stateful Drive and Graph HTTP fixtures for synthetic folder journeys."""

import asyncio
import re
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass

import httpx
import pytest
from aiohttp import web
from pyfly.client import HttpxClientAdapter

from koinon.integrations.content_sources.google_drive import GoogleDriveSource
from koinon.integrations.content_sources.microsoft import OneDriveSource, SharePointSource

ADAPTERS = {"google_drive": GoogleDriveSource, "onedrive": OneDriveSource, "sharepoint": SharePointSource}
GRAPH = "https://graph.microsoft.com/v1.0/drives/drive"
PDF = "application/pdf"
WORKBOOK = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@dataclass(frozen=True)
class Entry:
    id: str
    name: str
    parent: str | None
    mime: str = ""
    content: bytes | None = None
    version: str | None = "v1"
    drive_id: str | None = "drive"

    def metadata(self, google):
        row = {"id": self.id, "name": self.name}
        if google:
            return {
                **row,
                "version": self.version,
                **({"driveId": self.drive_id} if self.drive_id is not None else {}),
                "parents": [self.parent] if self.parent else [],
                "mimeType": self.mime if self.content is not None else "application/vnd.google-apps.folder",
                "capabilities": {"canDownload": self.content is not None},
                "size": str(len(self.content or b"")),
            }
        return {
            **row,
            **({"eTag": self.version} if self.version is not None else {}),
            "parentReference": {"driveId": "drive", **({"id": self.parent} if self.parent else {})},
            "size": len(self.content or b""),
            **({"file": {"mimeType": self.mime}} if self.content is not None else {"folder": {}}),
        }


class LoopbackTransport(httpx.AsyncHTTPTransport):
    def __init__(self, port, host):
        super().__init__(trust_env=False)
        self.port, self.host = port, host

    async def handle_async_request(self, request):
        url = request.url
        if (url.scheme, url.host, url.port) != ("https", self.host, None):
            raise AssertionError(f"Unexpected provider origin {url.scheme}://{url.host}")
        # Rewrite only the socket destination after the adapter has validated the provider URL.
        local = url.copy_with(scheme="http", host="127.0.0.1", port=self.port)
        forwarded = httpx.Request(
            request.method,
            local,
            headers=request.headers,
            stream=request.stream,
            extensions=request.extensions,
        )
        return await super().handle_async_request(forwarded)


class Provider:
    def __init__(self):
        self.entries = {}
        self.history = []
        self.graph_history_start = 0
        self.graph_snapshots = {}
        self.requests = []
        self.page_limit = 1000
        self.content_barriers = {}

    @contextmanager
    def pause_download(self, identifier):
        requested, release = asyncio.Event(), asyncio.Event()
        self.content_barriers[identifier] = (requested, release)
        try:
            yield requested
        finally:
            release.set()
            del self.content_barriers[identifier]

    def put(self, entry):
        self.entries[entry.id] = entry
        self.history.append((entry.id, entry, entry.drive_id))

    def remove(self, identifier):
        entry = self.entries.pop(identifier)
        self.history.append((identifier, None, entry.drive_id))

    @asynccontextmanager
    async def source(self, scope, tokens):
        google = scope.account.provider == "google_drive"
        transport = LoopbackTransport(self.port, "www.googleapis.com" if google else "graph.microsoft.com")
        async with httpx.AsyncClient(transport=transport, trust_env=False) as http:
            client = HttpxClientAdapter(client=http)
            async with ADAPTERS[scope.account.provider](scope, tokens, http_client=client) as source:
                yield source

    async def respond(self, request):
        self.requests.append((request.method, request.path, dict(request.query)))
        if request.method != "GET":
            raise web.HTTPMethodNotAllowed(request.method, ("GET",))
        if request.headers.get("Authorization") != "Bearer access-one":
            raise web.HTTPUnauthorized()
        path = request.path
        query = request.query
        google = path.startswith("/drive/v3/")
        prefix = "/drive/v3/" if google else "/v1.0/drives/drive/"
        if not path.startswith(prefix):
            raise web.HTTPNotFound()
        tail = path.removeprefix(prefix)
        if tail == "changes/startPageToken":
            return web.json_response({"startPageToken": str(len(self.history))})
        if tail in {"root/delta", "changes"}:
            return self.changes(google, query)
        if google and tail == "files":
            parent = re.fullmatch(r"'([^']+)' in parents and trashed = false", query.get("q", ""))
            if not parent or query.get("corpora") != ("drive" if query.get("driveId") else "user"):
                raise web.HTTPBadRequest()
            return self.children(parent[1], google, query)
        match = re.fullmatch(r"items/([^/]+)/children", tail)
        if match and not google:
            return self.children(match[1], google, query)
        if tail == "root" and not google:
            return web.json_response(self.entries["drive"].metadata(False))
        if google and tail == "files/root":
            root = next(
                (entry for entry in self.entries.values() if entry.drive_id is None and entry.parent is None),
                None,
            )
            if root is None:
                raise web.HTTPNotFound()
            return web.json_response(root.metadata(True))
        match = re.fullmatch(r"files/([^/]+)" if google else r"items/([^/]+)(/content)?", tail)
        if not match or match[1] not in self.entries:
            raise web.HTTPNotFound()
        entry = self.entries[match[1]]
        if query.get("alt") == "media" or tail.endswith("/content"):
            if entry.content is None:
                raise web.HTTPBadRequest()
            if barrier := self.content_barriers.get(entry.id):
                requested, release = barrier
                requested.set()
                await release.wait()
            return web.Response(body=entry.content, content_type=entry.mime)
        return web.json_response(entry.metadata(google))

    def children(self, parent, google, query):
        rows = [entry.metadata(google) for entry in self.entries.values() if entry.parent == parent]
        offset = int(query.get("pageToken" if google else "$skiptoken", 0))
        requested = int(query["pageSize" if google else "$top"])
        end = offset + min(requested, self.page_limit)
        result = {"files" if google else "value": rows[offset:end]}
        if end < len(rows):
            if google:
                result["nextPageToken"] = str(end)
            else:
                result["@odata.nextLink"] = (
                    f"{GRAPH}/items/{parent}/children?$top={requested}&$skiptoken={end}"
                )
        return web.json_response(result)

    def graph_inventory(self, token, query):
        if token is None:
            revision = len(self.history)
            offset = 0
            self.graph_snapshots[revision] = tuple(self.entries.values())
        else:
            page = re.fullmatch(r"snapshot-(\d+)-(\d+)", token)
            if not page or int(page[1]) not in self.graph_snapshots:
                raise web.HTTPBadRequest()
            revision, offset = int(page[1]), int(page[2])
        if revision < self.graph_history_start:
            return self.expired_graph_cursor()
        inventory = self.graph_snapshots[revision]
        limit = min(self.page_limit, int(query.get("$top", self.page_limit)))
        rows = inventory[offset : offset + limit]
        end = offset + len(rows)
        if end < len(inventory):
            continuation = {
                "@odata.nextLink": f"{GRAPH}/root/delta?$top={limit}&token=snapshot-{revision}-{end}"
            }
        else:
            continuation = {"@odata.deltaLink": f"{GRAPH}/root/delta?token={revision}"}
        return web.json_response({"value": [entry.metadata(False) for entry in rows], **continuation})

    @staticmethod
    def expired_graph_cursor():
        return web.json_response(
            {"error": {"code": "resyncChangesApplyDifferences"}},
            status=410,
            headers={"Location": f"{GRAPH}/root/delta"},
        )

    def changes(self, google, query):
        token = query.get("pageToken" if google else "token")
        if not google and (token is None or token.startswith("snapshot-")):
            return self.graph_inventory(token, query)
        if token != "latest" and (not token or not token.isdecimal()):
            raise web.HTTPBadRequest()
        offset = len(self.history) if token == "latest" else int(token)
        if not google and offset < self.graph_history_start:
            return self.expired_graph_cursor()
        rows = []
        window = self.history[offset : offset + self.page_limit]
        for identifier, entry, drive_id in window:
            if google:
                if query.get("driveId") and drive_id != query["driveId"]:
                    continue
                if query.get("restrictToMyDrive") == "true" and drive_id is not None:
                    continue
                change = {"file": entry.metadata(True)} if entry else {"removed": True}
                rows.append({"fileId": identifier, "changeType": "file", **change})
            else:
                rows.append(entry.metadata(False) if entry else {"id": identifier, "deleted": {}})
        end = offset + len(window)
        complete = end == len(self.history)
        if google:
            return web.json_response(
                {"changes": rows, "newStartPageToken" if complete else "nextPageToken": str(end)}
            )
        link = f"{GRAPH}/root/delta?token={end}"
        return web.json_response({"value": rows, "@odata.deltaLink" if complete else "@odata.nextLink": link})


@pytest.fixture
async def provider_http():
    server = Provider()
    server.put(Entry("drive", "Library", None))
    server.put(Entry("selected", "Selected", "drive"))
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", server.respond)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        server.port = runner.addresses[0][1]
        yield server
    finally:
        await runner.cleanup()
