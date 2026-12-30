# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Parallel BuildKit bake definition for the four CI dev/e2e images (#2136).
#
# Shared by docker-build, frontend-e2e legs, and e2e-image-warm via
# .github/actions/build-joidy-images so tags, per-service GHA cache scopes,
# and frontend UID/GID build args stay in lockstep.

variable "RUNNER_UID" {
  default = "1000"
}

variable "RUNNER_GID" {
  default = "1000"
}

group "default" {
  targets = ["api", "ai-service", "worker", "yjs", "frontend"]
}

target "api" {
  context    = "./api"
  tags       = ["d4mag3/joidy-api:latest", "joidy-api:dev"]
  cache-from = ["type=gha,scope=api"]
  cache-to   = ["type=gha,mode=max,scope=api"]
}

target "ai-service" {
  context    = "./ai-service"
  tags       = ["d4mag3/joidy-ai-service:latest", "joidy-ai-service:dev"]
  cache-from = ["type=gha,scope=ai-service"]
  cache-to   = ["type=gha,mode=max,scope=ai-service"]
}

target "worker" {
  context    = "./worker"
  tags       = ["d4mag3/joidy-worker:latest", "joidy-worker:dev"]
  cache-from = ["type=gha,scope=worker"]
  cache-to   = ["type=gha,mode=max,scope=worker"]
}

target "yjs" {
  context    = "./yjs"
  tags       = ["d4mag3/joidy-yjs:latest", "joidy-yjs:dev"]
  cache-from = ["type=gha,scope=yjs"]
  cache-to   = ["type=gha,mode=max,scope=yjs"]
  args = {
    UID = RUNNER_UID
    GID = RUNNER_GID
  }
}

target "frontend" {
  context    = "./frontend"
  target     = "development"
  tags       = ["d4mag3/joidy-frontend:latest", "joidy-frontend:dev"]
  cache-from = ["type=gha,scope=frontend"]
  cache-to   = ["type=gha,mode=max,scope=frontend"]
  args = {
    UID = RUNNER_UID
    GID = RUNNER_GID
  }
}
