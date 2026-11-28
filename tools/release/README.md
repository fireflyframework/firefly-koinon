<!-- Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0 -->
# Hosted release assembly and qualification

This operator assembles release candidates and retains their evidence. It never creates a tag, publishes a release, uploads packages to a registry, changes a product service or deletes retained data. Publication and external-client acceptance remain separate gates.

The product source commit and the workflow-tools commit are different inputs. A new workflow can qualify the frozen `26.11.11` product commit `8baa0b2172de7d266b0b0bb9d60ee0466d1c2aa3` without adding release tooling to that product archive. Both revisions are recorded in provenance. Do not substitute the current main commit merely because it contains newer tooling.

## Before dispatch

1. Review and merge the operator changes. The workflow must be available in the repository; pull requests execute only its inert operator tests.
2. Choose a full 40-character product commit already merged into main. Every product/SDK/desktop manifest must contain the requested final CalVer. Its exact-commit Product, Headless SDKs, Integrations and Documentation workflows must have completed successfully. A green run for a different commit is insufficient. The latest matching workflow attempt is authoritative. For product commits after the protected v26.11.12 release, its exact-commit Maven and Gradle consumer checks must also pass. If its path filter skipped the merged commit, dispatch that workflow on `main` while it still points to the selected commit.
3. Confirm the reviewed tools revision and available hosted-runner capacity. The minimum free-disk floor is **16 GiB**, checked before assembly commands and qualification stages. The workflow does not remove preinstalled runner tools or lower this floor to make a build fit. An insufficient runner fails explicitly.
4. Dispatch the workflow from the reviewed branch, then record the resulting workflow SHA and run ID:

```sh
gh workflow run release-assembly.yml \
  --repo fireflyframework/firefly-koinon --ref main \
  -f source_commit=8baa0b2172de7d266b0b0bb9d60ee0466d1c2aa3 \
  -f version=26.11.11
```

The example selects a product revision; it does not assert that its hosted qualification or publication has completed. Check the current run before making that claim. Source and operator checkout credentials are not persisted. Token-bearing steps use read-only permissions to query source CI and retrieve reviewed Chroma artifacts. Build and installed-test subprocesses receive restricted environments without provider credentials or source `PYTHONPATH`.

## Gates and retained evidence

| Gate | What it proves |
| --- | --- |
| Source admission | Exact clean commit, main ancestry, consistent final versions and successful exact-source CI. |
| Asset assembly | Git-archive source snapshot, source unchanged by builds, legal notices, archive safety, wheel payload/RECORD checks, Java 21 bytecode and explicit payload allowlist. |
| Independent delivery check | Separate reread of archive contents, source identity and all original checksums; finalization binds the report to the original inventory and checksum-file hashes. |
| Installed runtime | Five exact release wheels installed without dependency resolution against the exported locked backend dependencies. Installed namespaces and wheel RECORD entries match bytes, import origins stay inside the isolated environment, and pinned tests run outside production source. |
| Named installed lanes | Real Office parsers, intake/processing, policy snapshots, ordinary folders, real PostgreSQL/pgvector installation and workers, and Python SDK tests. The selected PostgreSQL lane must execute every case without skips. Full source CI is a separate prerequisite, not relabeled as installed-wheel testing. |
| External SDK consumers | The released TypeScript archive, Java JAR and Angular archive compile/run through existing consumer fixtures. Angular uses the reviewed third-party lock with only the two product archive entries replaced; both complete installed product payloads must match their archives. MCP tests execute the built bridge, which is compared with the released MCPB. These are controlled tests, not actual Claude-client acceptance. |
| Documentation | Strict packaged MkDocs build and the repository's rendered-site link, branding and font checks. |
| Final inventory | Exactly 18 named files, complete checksums, unique SBOM references and validation against the SHA-256-pinned official CycloneDX 1.5 schema. |

The five-wheel environment includes the four runtime distributions and the Python SDK. Its dependency export retains the backend lock's exact PyFly Git revision and registry hashes. It excludes editable local projects; release wheels are installed with `--no-deps`. The package manager's dependency check must pass. No production package source is copied into the test snapshot. Test files, migration/operator fixtures and SDK contract fixtures come from exact Git blobs, with hashes retained.

The runner owns a temporary PostgreSQL service exposed only on loopback port `5439`. Only the named PostgreSQL lane receives its test URLs. Tests use the existing owned fixture lifecycle; no Azure, external model, mail or user database credentials are supplied. Test subprocesses have per-test and per-lane time limits. The workflow has a 120-minute overall limit. Failures and skips are recorded, not converted into acceptance.

## Qualify production Chroma

For a product commit after the last pre-Chroma release, use the reviewed workflow on `main` twice. The first dispatch freezes candidates. The second assembles the product after the SRE and Security engineer have reviewed the target evidence. The operator uses Git ancestry against the immutable `v26.11.12` commit to preserve historical assembly. A missing recipe, missing approval, or older version string on a newer commit cannot skip the gate.

1. Dispatch Release assembly with `operation=qualify-chroma`, the full merged `source_commit`, and its `version`. Each native Linux runner builds its two Docker images, runs the source checkout’s `deploy/chroma/qualify.py`, and exports the exact image archives, native build inventory, Syft and Trivy reports, and seven JUnit reports including original-volume rollback. The jobs record runner capacity. Check the two job results and the available disk before reviewing an initial clean Cargo build.
2. Download both artifacts from that successful run. They are named `chroma-<source_commit>-<arch>-<run_attempt>`, where `arch` is `amd64` or `arm64`. Hash each `candidate.json` with SHA-256. Every file it names must remain available. The two native jobs deploy those exact images on the supported reference targets, GitHub-hosted Linux AMD64 (`ubuntu-24.04`) and ARM64 (`ubuntu-24.04-arm`). Each job places the database and its restored copy on separate 1 GiB ext4 filesystems with dedicated Docker volumes, requires 64 MiB of free space, and starts a test alert receiver. These limits describe the reference workload. Use the GitHub Actions job URL as the target identifier. Record the run attempt and runner label alongside it. The support claim covers this reproducible profile.
3. Submit the sanitized review bundle described below through the repository review process. The operator on `main` supplies the trusted review. Security dispositions cover the exact scanner occurrences for the frozen files. The SRE reviews capacity against each target’s configured limits, confirmed delivery to its real alert receiver, authenticated readiness, and backup restoration on a fresh volume. Keep credentials, certificates with private keys, and customer data out of this bundle.
4. Dispatch Release assembly on `main` with `operation=assemble` and the same source and version. Assembly downloads both archives by the reviewed run ID, checks every inventory hash and Docker layer, and includes the images and raw evidence under `evidence/chroma/`. Its qualification and provenance identify both candidates. Expired artifacts require a fresh candidate run and review.

### Chroma review bundle

Store `approval.json` under `tools/release/chroma-approvals/<source_commit>/` in the reviewed operator revision. Set `source_commit`, integer `run_id` and `run_attempt`, and `platforms.amd64.candidate_sha256` and `platforms.arm64.candidate_sha256`. Put each platform’s records in its own `amd64/` or `arm64/` directory. Each platform uses the full `linux/amd64` or `linux/arm64` name and Docker image IDs keyed by `chroma` and `ingress`.

| File | Required observation |
| --- | --- |
| `security.json` | `source_commit`, `platform`, `images`, `candidate_sha256` and `dispositions`. For each Trivy occurrence record `scan` (`chroma`, `ingress`, or `cargo`), original `target`, `advisory`, `package_id`, installed `version`, `disposition` (`not_affected` or explicitly `accepted_risk`), nonempty `rationale`, and an HTTPS `reference` to the security decision. An empty list is valid only for scans with no findings. |
| `target.json` | The same four identity fields, the Koinon Actions job URL in `target_id`, its positive integer `run_attempt`, the architecture-specific `runner_label`, `recovery_scope` of `same-version`, per-image `memory_limit_bytes`, volume `disk_limit_bytes`, and `minimum_free_bytes`. Use the target’s measured workload and configured limits. |
| `capacity.json` | The same `target_id` and `images`, a positive `completed_operations` count, and measured `peak_memory_bytes` for each image during that workload. |
| `monitor.json`, `pressure.json` | The production Chroma monitor’s JSON from normal authenticated operation and from a controlled alert exercise. Retain actual `service`, `alerts`, `free_bytes`, and `capacity_bytes` observations. |
| `receiver.json` | Export the received alert’s `payload`, `receiver`, `delivery_id` and `target_id` from the target’s alert receiver. The payload must match `pressure.json`. Copy the receiver’s delivery ID and payload from the candidate’s `capacity.json` (`receiver_receipts`). |
| `before.json`, `restored.json` | For each observation record the same `target_id`, `images` and cold `archive_sha256`, the actual `volume` identity, and a nonempty `records` map from exercise record keys to SHA-256 digests of their canonical contents. Use the `restart/a` and `restart/b` record digests observed in `seed.junit.xml` and `restore.junit.xml`. The candidate’s `capacity.json` identifies the data and restore volumes. |
| `recovery.md` | The reviewed same-version recovery procedure for that target and image. An upgrade or cross-version rollback claim needs its own separately exercised compatibility path. |

## Asset and dependency boundaries

`package_release.py` is the reviewed local control packager, moved into the repository with its safety tests. Its default remains offline. Fresh hosted runners explicitly enable npm lockfile downloads and uv/Maven build dependencies. Dependency installation occurs in the new archived build snapshot. A failed run retains diagnostics and is never reused as a completed candidate.

The initial packager produces 14 payloads. Finalization adds the Java POM, `SBOM.cdx.json` and `RELEASE-PROVENANCE.json`, then rewrites `SHA256SUMS` to cover all 17 payload files. The final receipt records all 18 files, including the checksum file itself. Only a completely successful run uploads the qualified candidate artifact. Failure uploads contain diagnostics, not advertised release payloads.

The SBOM distinguishes declared Python/npm locks, resolved Maven dependencies and the observed installed qualification environment. Optional, test and build dependencies are labeled; this is not presented as a runtime-only dependency graph. The official schema is downloaded from its versioned URL, checked against a fixed SHA-256 and retained in evidence. Schema references are not fetched dynamically. New fields requiring additional schemas must be explicitly reviewed.

Provenance is an **unsigned** in-toto/SLSA-shaped statement, not a signed GitHub attestation or a claim of a SLSA assurance level. It identifies the source and tooling commits, workflow run and payload hashes. Archive timestamps and Java output timestamps use the source commit epoch; observed package hashes remain authoritative. A successful build does not by itself prove bit-for-bit reproducibility across different toolchains.

The qualified artifact retains assets, command logs, dependency observations, test-input hashes, JUnit reports and qualification receipts for 14 days. Build snapshots, virtual environments and dependency directories are excluded. Download the qualified artifact and independently verify its complete inventory before any later publication. Publish those exact bytes; rebuilding later produces a different candidate requiring qualification.

## Local operator checks

### Verify the packaged Angular consumer

Use the same helper as hosted assembly with two already-built archives:

```sh
node frontend/scripts/smoke-consumer.mjs \
  --angular-archive /absolute/path/fireflyframework-koinon-angular-26.11.12.tgz \
  --sdk-archive /absolute/path/fireflyframework-koinon-sdk-26.11.12.tgz \
  --version 26.11.12 \
  --work-dir /absolute/path/to/a-new-consumer-directory
```

The new directory retains the installed host and `consumer-receipt.json`. The helper checks archive identities, version, dependency contracts, every installed product file, and the unchanged registry graph. It snapshots both archives, replaces only their entries in a temporary copy of the fixture lock, and runs `npm ci --ignore-scripts` followed by the host build. The source fixture and its lock remain unchanged. No SDK source link is installed.

Without archive options, the helper packs the current `frontend/dist/koinon-angular` and `sdk/typescript` builds. Build the SDK first with `npm --prefix sdk/typescript run build`; `npm --prefix frontend run smoke:consumer` builds Angular and runs the helper. Set `TMPDIR` to your session scratch directory or supply `--work-dir` to retain the qualification outside the checkout.

If the product dependency contract changed, review and update the fixture dependency lock before retrying. Do not use `--force`, remove integrity values, or replace the registry graph with a fresh resolution. After any failed run, inspect its output and retry into a new directory; the helper refuses to overwrite an earlier qualification directory. The receipt records the input-lock hash and both archive integrity values. Hosted assembly retains it as `angular-consumer-receipt.json`.

Run the focused helper checks with `npm --prefix frontend run test:consumer`.

### Check the release operator

These tests use small inert fixtures and do not install dependencies, assemble packages, open product services or publish:

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=tools/release \
  python3 -m unittest discover -s tools/release/tests -v
actionlint .github/workflows/release-assembly.yml
```

Run the repository Python linter against `tools/release` as well. The hosted assembly environment additionally installs `jsonschema==4.26.0` for official SBOM validation. The real hosted job must complete before claiming installed-artifact or end-to-end release qualification; passing operator tests establishes only the operator's tested invariants.
