#!/bin/sh
# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
# Build on the builder CPU and link against the target's GNU runtime.
set -eu
case "$TARGETARCH" in
    amd64) triplet=x86_64-linux-gnu; target=x86_64-unknown-linux-gnu; compiler=g++-x86-64-linux-gnu ;;
    arm64) triplet=aarch64-linux-gnu; target=aarch64-unknown-linux-gnu; compiler=g++-aarch64-linux-gnu ;;
    *) exit 1 ;;
esac
printf 'export CARGO_BUILD_TARGET=%s\n' "$target" > /build/env
if [ "$BUILDARCH" = "$TARGETARCH" ]; then
    printf 'export TARGET_STRIP=strip TARGET_HEADER=/usr/include/c++/14/bits/stl_bvector.h\n' >> /build/env
    exit 0
fi
sed -i -e 's|http://deb.debian.org/debian-security|http://snapshot.debian.org/archive/debian-security/20261119T000000Z|g' \
    -e 's|http://deb.debian.org/debian$|http://snapshot.debian.org/archive/debian/20261119T000000Z|g' \
    -e '/^Signed-By:/a Check-Valid-Until: no' /etc/apt/sources.list.d/debian.sources
apt-get update
apt-get install -y --no-install-recommends "$compiler"
rustup target add "$target" --toolchain "$(rustc -vV | sed -n 's/^release: //p')-$(rustc -vV | sed -n 's/^host: //p')"
header="/usr/$triplet/include/c++/14/bits/stl_bvector.h"
echo "d17336c83d5b5f17fcfab5712e091446995ccfb65351bd0798baccdd41e00b8d  $header" | sha256sum -c -
patch --batch --fuzz=0 "$header" < /build/gcc14.patch
echo "ab4c932c30b105dcd200f6e17b166e60c215a7f67703131ce9131e7ae81f6a36  $header" | sha256sum -c -
suffix=$(echo "$target" | tr '-' '_')
target_key=$(echo "$suffix" | tr '[:lower:]' '[:upper:]')
printf 'export CARGO_TARGET_%s_LINKER=%s-gcc\n' "$target_key" "$triplet" >> /build/env
printf 'export CC_%s=%s-gcc CXX_%s=%s-g++ AR_%s=%s-ar\n' "$suffix" "$triplet" "$suffix" "$triplet" "$suffix" "$triplet" >> /build/env
printf 'export TARGET_STRIP=%s-strip TARGET_HEADER=%s\n' "$triplet" "$header" >> /build/env
