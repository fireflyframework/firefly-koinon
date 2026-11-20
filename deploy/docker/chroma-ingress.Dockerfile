# Copyright 2026 Firefly Software Foundation
# SPDX-License-Identifier: Apache-2.0
FROM nginx@sha256:caf4e1e032a20f9c3c5e28fc7f25ffd768ad8677b4975c54193075997b3a97e3

USER root
RUN apk add --no-cache --upgrade 'libxslt=1.1.43-r4' 'zlib=1.4-r0' 'libssl3=3.5.9-r1' 'libcrypto3=3.5.9-r1'

USER 65534:65534
# A healthy ingress has authenticated to its configured collection over TLS.
HEALTHCHECK --interval=10s --timeout=5s --start-period=3s --retries=3 \
    CMD ["sh", "/tls/ready.sh"]

ENTRYPOINT ["nginx"]
CMD ["-c", "/tls/nginx.conf", "-g", "daemon off;"]
