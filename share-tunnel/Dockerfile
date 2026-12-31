# SPDX-FileCopyrightText: 2026 Axel-DaMage
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# share-tunnel — supervised cloudflared quick tunnel (#2572).
#
# Runs `cloudflared tunnel --no-autoupdate --url http://share-proxy:8080`
# (outbound-only, no Cloudflare account), scrapes the ephemeral
# https://*.trycloudflare.com URL out of its output and registers it with the
# API (`/internal/share-tunnel/*`, X-Internal-Secret). The proxy it points at
# whitelists share routes only — this container never sees app traffic.
ARG ALPINE_TAG=3.21
FROM alpine:${ALPINE_TAG}

# Pinned cloudflared release; override at build time to upgrade.
ARG CLOUDFLARED_VERSION=2026.12.2
ARG TARGETARCH

RUN apk add --no-cache bash curl ca-certificates \
    && case "$TARGETARCH" in \
         amd64) CF_ARCH=amd64 ;; \
         arm64) CF_ARCH=arm64 ;; \
         *) echo "unsupported TARGETARCH: $TARGETARCH" >&2; exit 1 ;; \
       esac \
    && curl -fsSL -o /usr/local/bin/cloudflared \
         "https://github.com/cloudflare/cloudflared/releases/download/${CLOUDFLARED_VERSION}/cloudflared-linux-${CF_ARCH}" \
    && chmod +x /usr/local/bin/cloudflared \
    && cloudflared --version

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# No ports published — the tunnel is outbound-only and the API is reached on
# the internal compose network.
ENTRYPOINT ["/entrypoint.sh"]
