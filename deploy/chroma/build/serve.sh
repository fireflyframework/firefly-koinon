#!/bin/sh
# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
set -eu
if [ "$#" -eq 1 ]; then
    case "$1" in
        --version|-V) exec cat /usr/share/doc/koinon-chroma/version.txt ;;
    esac
fi
if [ "$#" -ne 2 ] || [ "$1" != run ] || [ ! -r "$2" ]; then
    echo 'Usage: run PATH_TO_READABLE_CHROMA_CONFIG' >&2
    exit 64
fi
export CONFIG_PATH="$2"
exec /usr/local/bin/chroma
