---
name: issue-sweep
description: Autonomous area-by-area codebase audit that files deduplicated, template-compliant GitHub issues until each area is exhausted, then moves to the next. Use when the user runs /issue-sweep, says "levanta issues por área", asks to audit an area and file findings, or wants the repo swept for actionable issues on joidy.
argument-hint: "[area ...] [--dry-run]"
allowed-tools:
  - read
  - grep
  - glob
  - exec
permissions:
  deny:
    - edit
    - write
    - notebook_edit
---

# /issue-sweep — Auditoría por áreas → Issues

Misión: revisar cada área del software en profundidad y subir issues accionables a GitHub hasta que un pase de auditoría completo del área no produzca ningún hallazgo nuevo (todo lo encontrado ya está reportado o no es accionable). Después, pasar al siguiente área. Los issues deben cumplir las plantillas y convenciones del repo para que cualquier PR futuro pase el checklist de `.github/PULL_REQUEST_TEMPLATE.md`.

**Read-only + issue filing.** Nunca modifiques código, docs ni configs. Las únicas escrituras permitidas son `gh issue create` y `gh project item-add`.

## Fase 0 — Contexto (siempre, en este orden)

1. `git fetch origin --prune` y anota el SHA de `origin/development` — toda evidencia se verifica contra esa ref (`Verified against development @ <sha>` va en el body).
2. Lee `AGENTS.md` del repo completo: es la rúbrica de auditoría (convenciones de paneles, iconos, motion, CLI parity #1825, query budgets #2124, integridad de install #1296/#1394, constraints).
3. Corpus de deduplicación:
   - `gh issue list --state open --limit 500 --json number,title,labels`
   - `gh issue list --state closed --limit 300 --search "sort:updated-desc" --json number,title`
   - Snapshot del board si existe: `~/.local/share/devin-reports/board-joidy.md` (proyecto #5 "Joidy-dev", owner `Axel-DaMage`).
4. `blank_issues_enabled: false` — todo issue debe llevar el cuerpo de una plantilla. No uses `gh issue create` sin body estructurado.

## Mapa de áreas

El argumento define el orden; sin argumento se recorre todo en este orden. Varios áreas se pueden pasar: `/issue-sweep api frontend`. `--dry-run` = auditar y reportar hallazgos sin crear issues.

| Área | Paths | Labels base | Foco de auditoría |
|------|-------|-------------|-------------------|
| `api` | `api/` | `backend`, `python` | Correctness, validación de payloads, authz, error handling (exception text leaks, `logger.exception`), llamadas sync dentro de `async def`, N+1 / query budgets (#2124), índices, paridad CLI (#1825) |
| `frontend` | `frontend/src/`, `frontend/e2e/` | `frontend` (+ `accessibility`, `ux`, `performance`, `javascript` según hallazgo) | Panel border standard (`var(--r)`), iconos solo vía `$lib/icons`/`DynamicIcon`, motion system (`$lib/utils/motion`), design tokens (nada de hex/px hardcodeados), a11y, listas no virtualizadas, peso de bundles (d3 meta-package), stores/`api.ts`, coverage e2e por ruta |
| `ai-service` | `ai-service/` | `ai-service`, `python` | Factory de providers, contratos de endpoints `/embed` `/classify` `/rag`, pool de DB (`pool_pre_ping`/`pool_recycle`), propagación de errores a api, timeouts/retries |
| `worker` | `worker/` | `worker`, `python` | Ciclo de vida de tasks asyncio, debounce/locks del vault watcher, escritura segura al vault (solo managed folders #1811), crash recovery (`PersistentEventLog`), retry de calendar sync, `/metrics` `/health` |
| `cli` | `cli/` | `python` | Paridad #1825: `--json` schemas completos, exit codes documentados, modo no-TTY sin prompts, `--help` al día, gaps de cobertura vs superficie de api |
| `desktop` + `yjs` | `desktop/`, `yjs/` | `infrastructure` según caso | IPC de Tauri, runtime pglite, auth del servidor yjs, superficie expuesta |
| `docs` | `docs/`, `AGENTS.md`, `README*`, `CONTRIBUTING*` | `documentation` | Drift vs código real (rutas, endpoints, counts, vars de `.env.example`), links rotos, convenciones documentadas que el código ya no cumple |
| `infra` | `.github/workflows/`, `scripts/`, `aur/`, `monitoring/`, `docker-compose*.yml`, `install.*`, `Makefile`, configs raíz | `infrastructure` + (`github_actions`, `docker_compose`, `supply-chain`, `compliance` según caso) | Action pinning (#2035), `timeout-minutes` en todos los jobs (#2033), path filters (#2031), secrets en workflows, `pull_request` vs `pull_request_target`, shellcheck, sync de imágenes postgres/requirements-dev, drift compose vs release, coverage de monitoring/alertas |
| `tests` | `api/tests/`, `ai-service/tests/`, `worker/tests/`, `cli/tests/`, `frontend/e2e/` | `testing` | Gaps de cobertura sobre módulos críticos, tests frágiles/flaky, query budgets sin cubrir, fixtures que no reflejan prod |

## Loop por área

Repite hasta agotar el área:

### 1. Auditar en paralelo (regla §11 — fan-out obligatorio)

Lanza 2–4 subagentes `subagent_explore` en background, cada uno con un charter disjunto dentro del área. Ejemplo para `api`:

- Auditor A — correctness/security: validación de payloads, authz por router, SQL/raw queries, secrets en logs.
- Auditor B — performance/concurrency: awaits faltantes, sync calls en `async def`, N+1, queries sin límite, caches.
- Auditor C — quality/error-handling/tests: `except Exception` sin `logger.exception`, responses de error inconsistentes, routers sin tests, drift vs `AGENTS.md`.

Prompt de cada auditor debe incluir: paths exactos, ruta de `AGENTS.md` a leer primero, la lista de "Known Issues" ya resueltos (no re-reportar), formato de salida exigido:

```
## <charter>
- [SEV: critical|high|medium|low] <título convencional>
  - Evidencia: `path/file.py:123` — qué está mal y por qué importa
  - Fix direction: una línea
  - Labels sugeridos: ...
```

Sin fixes de código, sin issues — solo hallazgos con evidencia `file:line` verificable. Si un hallazgo es intencional según `AGENTS.md` o ya tiene issue, no lo reporta.

### 2. Consolidar y deduplicar (padre)

- Fusiona hallazgos duplicados entre auditores.
- Por cada candidato: `gh issue list --state all --search "<términos clave>" --limit 20` (open y closed). Descartar si ya existe abierto, cerrado como fixed, o es wontfix/duplicate.
- Bundlear hallazgos relacionados del mismo módulo/archivo en un solo issue (precedente del repo: "small perf fixes bundle", "minor corrections bundle"). Un issue = un problema coherente con acceptance criteria propios.

### 3. Clasificar y redactar

- **Tipo/título**: conventional commit — `fix(<scope>):`, `perf(<scope>):`, `security(<scope>):`, `refactor(<scope>):`, `docs:`, `ci:`, `test(<scope>):`, `chore(<scope>):`. Scopes válidos: `api`, `frontend`, `worker`, `ai-service`, `cli`, `desktop`, `docker`, `db`, `i18n`, `github`.
- **Labels** (canónicas, en inglés): siempre `urgency:*` + `priority:P*`; área/domínio según tabla; `ready-to-implement` cuando los acceptance criteria son concretos y verificables; `bug` solo para comportamiento incorrecto real, `enhancement` para features.
- **Priorización**:
  - `urgency:critical` + `priority:P0/P1` — vuln de seguridad, pérdida de datos, fuga de secretos.
  - `urgency:high` + `priority:P1/P2` — comportamiento incorrecto, corrupción, memory leaks, crashes.
  - `urgency:medium` + `priority:P2` — mejora importante, refactor, UX, perf.
  - `urgency:low` + `priority:P3` — chore, docs, limpieza menor.
  - `urgency:backlog` + `priority:P3` — nice-to-have sin urgencia.

### 4. Crear el issue

```bash
gh issue create --title "perf(api): ..." \
  --label "backend,performance,urgency:medium,priority:P2,ready-to-implement" \
  --body "$(cat <<'EOF'
## Summary

<qué está mal, en 1-3 líneas>

Verified against development @ <sha>.

## A. <sub-problema>

- `path/file.py:123` — evidencia concreta
- `path/other.ts:45` — ...

**Fix:** dirección de solución en una línea.

## B. <sub-problema>   (si aplica)

## Acceptance criteria

- [ ] <criterio verificable>
- [ ] <criterio verificable>

## Notes

<relación con issues previos, riesgos, follow-ups — opcional>
EOF
)"
```

Reglas del body:
- Inglés obligatorio. Tono técnico, sin relleno.
- Toda afirmación de código lleva `file:line` — sin evidencia no hay issue.
- Si el fix toca un endpoint/feature user-facing → acceptance criterion de paridad CLI (#1825). Si toca rutas del frontend → criterion de E2E spec (`frontend/e2e/<route>.spec.ts`, lo exige el PR template). Si toca queries calientes → criterion de query budget (#2124).
- Referencia issues relacionados (`follow-up to #N`, `relates to #N`).

### 5. Board y tracking

- Si el proyecto #5 no recoge el issue automáticamente: `gh project item-add 5 --owner Axel-DaMage --url <issue-url>`. Status `Todo` por defecto; nunca `In progress` (eso lo marca el dispatch).
- Anota cada issue creado en el reporte final.

### 6. Criterio de término del área

Un área está **agotada** cuando un pase de auditoría completo (todos los charters) produce solo hallazgos que ya existen como issues o no son accionables. Entonces pasa al siguiente área. Si el usuario pasó un área específica, termina tras agotarla y reporta.

## Guardarraíles

- **Sin código**: solo lectura + `gh issue`. Nada de branches, commits ni worktrees.
- **Dedup es obligatorio**: nada se sube sin verificar open+closed. Preferible perder un hallazgo duplicado que spamear el tracker.
- **Nada de issues no accionables**: cada issue debe poder convertirse en PR sin más refinamiento (`ready-to-implement`). Si falta spec, márcalo `needs-refinement` en vez de `ready-to-implement`.
- **Volumen**: si un área produce >15 issues, bundlear más agresivamente y priorizar — la señal importa más que el count.
- **`--dry-run`**: con el flag, fases 1–3 completas pero reporta la tabla de hallazgos sin `gh issue create`. Úsalo primero si el usuario lo pide o si el área es nueva en el sweep.
- **Falsos positivos**: verificar contra `AGENTS.md` (sección "Known Issues" lista fixes ya hechos — no re-reportar), `.github/` configs y docs antes de afirmar que algo es un bug.

## Reporte final

Tabla consolidada por área: issues creados (`#N — título — labels`), hallazgos descartados por duplicado (con el issue existente), área agotada sí/no, y siguientes áreas pendientes si el sweep quedó a medias.
