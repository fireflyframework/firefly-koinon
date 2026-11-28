# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
FROM nginx:1.30.8-alpine-slim@sha256:e9eaa7298465eab06d618c51556fdcf3fb5061f9ff40bd28ee898fbd7ee7f900

USER root
RUN apk add --no-cache --upgrade 'curl=8.23.0-r0' 'zlib=1.4-r0' 'libssl3=3.5.9-r1' 'libcrypto3=3.5.9-r1'

USER 65534:65534
# A healthy ingress has authenticated to its configured collection over TLS.
HEALTHCHECK --interval=10s --timeout=5s --start-period=3s --retries=3 \
    CMD ["sh", "/tls/ready.sh"]

ENTRYPOINT ["nginx"]
CMD ["-c", "/tls/nginx.conf", "-g", "daemon off;"]
