# firefly koinon

![firefly koinon, your corporate brain](brand/repository-banner.svg)

koinon brings documents, datasets and reviewed knowledge into one place so people can find what their organization knows, ask questions and inspect the evidence behind an answer.

Use Library to organize and update sources, Chat to explore knowledge, and Settings to manage access and configuration. Proposed knowledge changes require human approval before they are applied. Use **Save as knowledge** below a completed Chat answer to edit one selected reply, choose a Library destination, and review a draft or publication proposal before separately confirming it. See the [reviewed knowledge flow](docs/guides/agents.md#save-a-reviewed-answer-as-knowledge).

The latest published release is [26.11.12](docs/releases/26.11.12.md). The [26.11.13 candidate notes](docs/releases/26.11.13.md) describe what is being qualified on this branch. Follow the [guided setup](docs/guides/knowledge-setup.md), and obtain versioned packages from [GitHub Releases](https://github.com/fireflyframework/firefly-koinon/releases). Start with [installation](docs/operations/installation.md), the [reference architecture](docs/concepts/architecture.md#reference-deployment) and [first start](docs/operations/first-start.md). Use the [deployment guide](docs/operations/production.md) to configure your environment and the [migration guide](docs/operations/storage-migration.md) to preserve existing installations and retained data.

The backend uses pyfly for application services, security, data access and agents. The API and durable workers run independently of the frontend. Typed Python, TypeScript and Java SDKs let Forge and other products add knowledge capabilities without installing Angular. Hosts that need an interface can use the Angular library or encapsulated custom elements.

PostgreSQL stores operational state, access grants, conversations and provenance. OIDC handles sign-in; persisted membership and scoped personal tokens control API access. Documents and datasets keep distinct identities and source bindings.

Original files, processed snapshots and private attachments support explicit local, S3, Azure Blob Storage and Google Cloud Storage profiles. See [storage configuration](docs/operations/storage.md) for provider installation, workload identity, bounds and the separate live-cloud acceptance requirements.

Read the [documentation](docs/index.md), [headless integration guide](docs/guides/headless.md) and [qualification record](docs/operations/qualification.md).

## Backend verification

Use Python 3.13 and a dedicated PostgreSQL 17 instance with pgvector on `127.0.0.1:55439`. Give its container 1 GiB of shared memory. The test database user needs permission to create databases and roles and install extensions. Use a disposable instance because integration tests create databases, apply migrations and exercise role grants.

From the repository root:

```sh
docker build --tag koinon-retention-fixture:ci packages/structured/tests/integration/minio
cd backend
uv sync --locked --python 3.13 --extra dev --extra storage-azure --extra storage-gcs --group minio-tests
export PYTHONPATH=src:../packages/canon/src:../packages/structured/src
export FLYQUERY_TEST_MINIO_IMAGE=koinon-retention-fixture:ci
export KOINON_CONTENT_SOURCES_TEST_PG_URL=postgresql://postgres@127.0.0.1:55439/postgres
export KOINON_ANSWER_PROOF_TEST_PG_URL="$KOINON_CONTENT_SOURCES_TEST_PG_URL"
export KOINON_ACCOUNT_OPERATION_TEST_PG_URL="$KOINON_CONTENT_SOURCES_TEST_PG_URL"
export KOINON_STRUCTURE_PUBLICATION_TEST_PG_URL="$KOINON_CONTENT_SOURCES_TEST_PG_URL"
uv run --no-sync python -m pytest tests
```

The [backend CI job](.github/workflows/product.yml) provisions the pinned PostgreSQL image and supplies this URL to the same suite. Tests requiring additional external services or qualification environments report their own prerequisites separately.

Code uses [Apache-2.0](LICENSE). Firefly names and marks remain protected trademarks; the code license grants no trademark rights.

Copyright 2026 Firefly Software Foundation. Made with ♥.
