# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later

FROM node:22-alpine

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
