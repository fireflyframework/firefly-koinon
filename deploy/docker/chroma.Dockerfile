# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
# Build context: deploy/chroma. The index pins include both GNU/Linux targets.
FROM --platform=$BUILDPLATFORM rust@sha256:f58923369ba295ae1f60bc49d03f2c955a5c93a0b7d49acfb2b2a65bebaf350d AS build
WORKDIR /src
ADD --checksum=sha256:f9bfd7e0ed61b2395f897f03a345162cefa45d8b75ac89fe94c08c1751a10cb1 https://codeload.github.com/chroma-core/chroma/tar.gz/11f3c7435e71024aa0a2b53710a28d3289d922d1 /inputs/chroma.tgz
ADD --checksum=sha256:481244d0812097b11fbaeef79f71d942b171617f9c9f9514e63acbe13e71ccdc https://codeload.github.com/swagger-api/swagger-ui/zip/refs/tags/v5.17.14 /inputs/swagger.zip
ADD --checksum=sha256:234cf4f4a04dc1f57e24b96cc0cd600cf2af460d4161ac5ecdd0af8e1f3b2a38 https://static.crates.io/crates/lru/lru-0.12.5.crate /inputs/lru.tgz
ADD --checksum=sha256:2e99fb7a497b1e3339bc746195567ed8d3e24945ecd636e3619d20b9de9e9149 https://static.crates.io/crates/libsqlite3-sys/libsqlite3-sys-0.30.1.crate /inputs/sqlite-sys.tgz
ADD --checksum=sha256:0a9c8e34352dad46006aa82836d5383bff9dc6bc9ce5a60553c05aa30e6ad1f9 https://sqlite.org/2026/sqlite-amalgamation-3540100.zip /inputs/sqlite.zip
ARG BUILDARCH
ARG TARGETARCH
COPY build/*.patch /build/
RUN set -eu; case "$BUILDARCH" in \
        amd64) arch=x86_64; hash=96553041f1a91ea0efee963cb16f462f5985b4d65365f3907414c360044d8065 ;; \
        arm64) arch=aarch_64; hash=6c554de11cea04c56ebf8e45b54434019b1cd85223d4bbd25c282425e306ecc2 ;; \
        *) exit 1 ;; esac; \
    curl -fsSL --retry 3 "https://github.com/protocolbuffers/protobuf/releases/download/v31.1/protoc-31.1-linux-${arch}.zip" -o /tmp/protoc.zip; \
    echo "$hash  /tmp/protoc.zip" | sha256sum -c -; \
    unzip -q /tmp/protoc.zip 'bin/protoc' 'include/*' -d /usr/local; \
    echo 'd17336c83d5b5f17fcfab5712e091446995ccfb65351bd0798baccdd41e00b8d  /usr/include/c++/14/bits/stl_bvector.h' | sha256sum -c -; \
    patch --batch --fuzz=0 /usr/include/c++/14/bits/stl_bvector.h < /build/gcc14.patch; \
    tar xf /inputs/chroma.tgz --strip-components=1; \
    mkdir backports; tar xf /inputs/lru.tgz -C backports; tar xf /inputs/sqlite-sys.tgz -C backports; \
    patch --batch --fuzz=0 -p1 -d backports/lru-0.12.5 < /build/lru.patch; \
    unzip -jo /inputs/sqlite.zip '*/sqlite3.c' '*/sqlite3.h' '*/sqlite3ext.h' -d backports/libsqlite3-sys-0.30.1/sqlite3; \
    printf '\n[patch.crates-io]\nlru = { path = "backports/lru-0.12.5" }\nlibsqlite3-sys = { path = "backports/libsqlite3-sys-0.30.1" }\n' >> Cargo.toml; \
    patch --batch --fuzz=0 -p1 < /build/Cargo.lock.patch
ENV SWAGGER_UI_DOWNLOAD_URL=file:///inputs/swagger.zip \
    CARGO_BUILD_JOBS=1 CMAKE_BUILD_PARALLEL_LEVEL=1 CARGO_NET_GIT_FETCH_WITH_CLI=true
COPY build/toolchain.sh /build/
RUN sh /build/toolchain.sh
RUN . /build/env && cargo fetch --locked --target "$CARGO_BUILD_TARGET"
ENV CARGO_PROFILE_RELEASE_DEBUG=0
RUN --network=none . /build/env && cargo build --frozen --release --target "$CARGO_BUILD_TARGET" \
    -p chroma-frontend --bin frontend_service --message-format=json-render-diagnostics > /tmp/cargo-artifacts.jsonl
COPY build/compile.sh /build/
RUN --network=none . /build/env && sh /build/compile.sh

FROM debian@sha256:a72b4433de1cf7d6bae0c4cee74d0547f58601a643b3375f070c51600d63b6b2 AS runtime-files
LABEL org.opencontainers.image.source="https://github.com/chroma-core/chroma" \
      org.opencontainers.image.revision="11f3c7435e71024aa0a2b53710a28d3289d922d1"
RUN set -eu; \
    sed -i -e 's|http://deb.debian.org/debian-security|http://snapshot.debian.org/archive/debian-security/20261127T000000Z|g' \
        -e 's|http://deb.debian.org/debian$|http://snapshot.debian.org/archive/debian/20261127T000000Z|g' \
        -e '/^Signed-By:/a Check-Valid-Until: no' /etc/apt/sources.list.d/debian.sources; \
    apt-get update; DEBIAN_FRONTEND=noninteractive apt-get upgrade -y --no-install-recommends; \
    apt-get install -y --no-install-recommends dumb-init libstdc++6; \
    rm -rf /var/lib/apt/lists/*; install -d -o 65534 -g 65534 /data
COPY --from=build /export/chroma /usr/local/bin/chroma
COPY --from=build /export/evidence /usr/share/doc/koinon-chroma/
RUN set -eu; ldd -r /usr/local/bin/chroma > /usr/share/doc/koinon-chroma/ldd.txt; \
    if grep -E 'not found|undefined symbol' /usr/share/doc/koinon-chroma/ldd.txt; then exit 1; fi; \
    awk '{ for (i=1;i<=NF;i++) if (substr($i,1,1)=="/") print $i }' /usr/share/doc/koinon-chroma/ldd.txt | sort -u > /tmp/libs; \
    while read -r lib; do real=$(realpath "$lib"); owner=$(dpkg-query -S "$real" || dpkg-query -S "$lib"); \
        printf '%s\t%s\t%s\n' "$real" "$owner" "$(sha256sum "$real" | cut -d' ' -f1)"; \
    done < /tmp/libs > /usr/share/doc/koinon-chroma/runtime-libraries.tsv; \
    rm /tmp/libs
COPY build/runtime.sh /build/runtime.sh
RUN sh /build/runtime.sh

FROM scratch
LABEL org.opencontainers.image.source="https://github.com/chroma-core/chroma" \
      org.opencontainers.image.revision="11f3c7435e71024aa0a2b53710a28d3289d922d1"
COPY --from=runtime-files /runtime/ /
WORKDIR /data
USER 65534:65534
HEALTHCHECK --interval=10s --timeout=5s --start-period=3s --retries=3 \
    CMD ["bash", "-ec", "exec 3<>/dev/tcp/127.0.0.1/8000; printf 'GET /api/v2/heartbeat HTTP/1.1\\r\\nHost: localhost\\r\\nConnection: close\\r\\n\\r\\n' >&3; IFS= read -r status <&3; [[ $status == 'HTTP/1.1 200 '* ]]"]
COPY --chmod=0555 build/serve.sh /usr/local/bin/serve-chroma
ENTRYPOINT ["dumb-init", "--", "/usr/local/bin/serve-chroma"]
CMD ["run", "/config.yaml"]
