# Base image pinned by multi-arch index digest (#1391). Dependabot (docker
# ecosystem) bumps tag + digest together; major/minor bumps are ignored so
# production stays aligned with CI's Node 22 LTS pin (#2036).
FROM node:22-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS base
WORKDIR /app

FROM base AS deps
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci

# Start from `base` (not `deps`) and COPY --from=deps --chown so node_modules
# lands in a single layer with the target UID/GID. Running `chown -R` on top of
# `FROM deps` caused overlayfs copy-up to duplicate the entire node_modules
# tree twice (~150 MB compressed / ~460 MB uncompressed bloat in CI e2e, #2136).
FROM base AS development
# Run the dev server as the host UID/GID (passed via docker-compose.dev.yml build
# args, defaulting to 1000). With a bind-mounted ./frontend:/app this ensures
# svelte-kit sync writes frontend/.svelte-kit/* owned by the host user, so no
# sudo is ever needed to clean them — even when the host UID is not 1000 (#886).
ARG UID=1000
ARG GID=1000
RUN getent group ${GID} >/dev/null || groupadd -g ${GID} appuser \
 && id -u ${UID} >/dev/null 2>&1 || useradd -u ${UID} -g ${GID} -m -s /bin/bash appuser \
 && chown ${UID}:${GID} /app
COPY --from=deps --chown=${UID}:${GID} /app/package.json /app/package-lock.json ./
COPY --from=deps --chown=${UID}:${GID} /app/node_modules ./node_modules
COPY --chown=${UID}:${GID} . .
USER ${UID}:${GID}
EXPOSE 3000
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]

FROM base AS build
# Build-time fallback only — the SPA resolves the API port at runtime from
# PUBLIC_API_PORT (compose env → $app/env/public), so `joidy up` port-fallback
# works without rebuilding the image (#1487).
ARG VITE_API_URL=http://localhost:8000
ENV VITE_API_URL=$VITE_API_URL
# Baked into the bundle as __GIT_SHA__ so dev mode can show which commit the
# build was cut from (.git is dockerignored — pass --build-arg GIT_SHA=$(git
# rev-parse --short HEAD) when building for local verification).
ARG GIT_SHA=
ENV VITE_GIT_SHA=$GIT_SHA
ENV NODE_OPTIONS=--max-old-space-size=4096

RUN chown node:node /app
COPY --from=deps --chown=node:node /app/package.json /app/package-lock.json ./
COPY --from=deps --chown=node:node /app/node_modules ./node_modules
COPY --chown=node:node . .

USER node
RUN npm run build

FROM base AS production
COPY --from=build --chown=node:node /app/build ./build
COPY --from=build --chown=node:node /app/package.json .
COPY --from=build --chown=node:node /app/package-lock.json .
RUN --mount=type=cache,target=/root/.npm npm ci --omit=dev --ignore-scripts \
 && chown -R node:node /app
USER node
ENV NODE_ENV=production
EXPOSE 3000
CMD ["node", "build"]
