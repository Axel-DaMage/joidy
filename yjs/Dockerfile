# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

# Digest-pinned like the other service images (#2036 convention): a floating
# `node:22-alpine` tag silently drifted the runtime away from CI's pinned
# Node 22 builds (#2316). Dependabot refreshes the digest monthly.
FROM node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400

ARG UID=1000
ARG GID=1000

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm ci --omit=dev 2>/dev/null || npm install --omit=dev

COPY server.js markdown.js ./

RUN deluser --remove-home node 2>/dev/null || true \
    && addgroup -g ${GID} appgroup \
    && adduser -D -u ${UID} -G appgroup appuser \
    && chown -R appuser:appgroup /app

USER appuser

EXPOSE 8003

CMD ["node", "server.js"]
