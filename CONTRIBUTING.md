# Guía de Contribución

¡Gracias por tu interés en contribuir a Joidy! Este documento te guiará a través del proceso.

## Índice

- [Código de Conducta](#código-de-conducta)
- [Certificado de Origen del Desarrollador (DCO)](#certificado-de-origen-del-desarrollador-dco)
- [Cómo Empezar](#cómo-empezar)
- [Primeros Pasos para Contribuir](#primeros-pasos-para-contribuir)
- [Estructura del Proyecto](#estructura-del-proyecto)
- [Convenciones de Código](#convenciones-de-código)
- [Guías de Estilo](#guías-de-estilo)
- [Commits](#commits)
- [Testing](#testing)
- [Pull Requests](#pull-requests)
- [Contribuciones con Asistencia de IA](#contribuciones-con-asistencia-de-ia)
- [Reportar Bugs](#reportar-bugs)
- [Solicitar Funcionalidades](#solicitar-funcionalidades)
- [Corregir una Traducción](#corregir-una-traducción)
- [Etiquetas y Triage de Issues](#etiquetas-y-triage-de-issues)
- [Ayuda](#ayuda)

---

## Código de Conducta

Este proyecto sigue un [Código de Conducta](CODE_OF_CONDUCT.md). Al participar, se espera que mantengas un ambiente respetuoso e inclusivo.

## Certificado de Origen del Desarrollador (DCO)

Joidy adopta el [Developer Certificate of Origin](https://developercertificate.org/) (DCO) v1.1 — el mismo mecanismo ligero usado por el kernel de Linux y los proyectos de la CNCF — en lugar de un CLA. Al contribuir certificas que tienes derecho a enviar tu trabajo y que lo licencias bajo `AGPL-3.0-or-later` (*inbound = outbound*: tu contribución entra bajo la misma licencia del proyecto; ver [LICENSE](LICENSE)).

### Cómo firmar tus commits

Cada commit de un Pull Request debe llevar el trailer `Signed-off-by:` con tu nombre real y correo. Añádelo con `git commit -s`:

```bash
git commit -s -m "feat: mi cambio"
```

Esto agrega una línea al final del mensaje:

```text
Signed-off-by: Tu Nombre <tu@email.com>
```

Para firmar commits ya existentes en tu rama sin reescribir sus mensajes:

```bash
git rebase --signoff development
```

El job `DCO` de CI (`.github/workflows/dco.yml`) verifica los trailers `Signed-off-by` en cada Pull Request y falla si algún commit no los lleva. Los commits de la automatización del propio repositorio (cuentas `*[bot]` como `dependabot[bot]`, y `github-actions`) están exentos del check.

### Contribuciones generadas por agentes de IA

Para código generado por agentes de IA (Devin, etc.) la política del proyecto es: el **operador humano** añade el `Signed-off-by:` al commit y asume la responsabilidad del DCO sobre el código generado.

### Texto del DCO

El texto canónico también está disponible en el archivo [`DCO`](DCO), en la raíz del repositorio:

```text
Developer Certificate of Origin
Version 1.1

Copyright (C) 2004, 2006 The Linux Foundation and its contributors.

Everyone is permitted to copy and distribute verbatim copies of this
license document, but changing it is not allowed.


Developer's Certificate of Origin 1.1

By making a contribution to this project, I certify that:

(a) The contribution was created in whole or in part by me and I
    have the right to submit it under the open source license
    indicated in the file; or

(b) The contribution is based upon previous work that, to the best
    of my knowledge, is covered under an appropriate open source
    license and I have the right under that license to submit that
    work with modifications, whether created in whole or in part
    by me, under the same open source license (unless I am
    permitted to submit under a different license), as indicated
    in the file; or

(c) The contribution was provided directly to me by some other
    person who certified (a), (b) or (c) and I have not modified
    it.

(d) I understand and agree that this project and the contribution
    are public and that a record of the contribution (including all
    personal information I submit with it, including my sign-off) is
    maintained indefinitely and may be redistributed consistent with
    this project or the open source license(s) involved.
```

## Cómo Empezar

### 1. Fork & Clone

```bash
git clone https://github.com/tu-usuario/joidy.git
cd joidy
```

### 2. Configura tu entorno

```bash
make setup   # crea .env desde .env.example, genera los secretos obligatorios
             # (POSTGRES_PASSWORD, INTERNAL_SECRET, INTERNAL_API_TOKEN)
             # y los directorios de datos
# Edita .env con tus claves (GEMINI_API_KEY, JOIDY_VAULT_PATH, SECRET_KEY, etc.)
make dev     # levanta frontend, api, ai-service y worker con hot reload
```

**Importante:** no uses `cp .env.example .env` + `make dev` directamente — `POSTGRES_PASSWORD` e `INTERNAL_SECRET` vienen vacíos en `.env.example` y `docker-compose.yml` los marca como obligatorios, así que compose aborta en el primer arranque. `make setup` (o `make start`, que hace setup + arranque guiado) los genera. Si aun así `make dev` falla con `<variable> is required`, genera el valor a mano y guárdalo en `.env` (`openssl rand -hex 24` para `POSTGRES_PASSWORD`, `openssl rand -hex 32` para `INTERNAL_SECRET`). `make doctor` verifica que todo quedó configurado.

### 3. Crea una rama

```bash
git checkout -b feat/mi-nueva-funcionalidad
```

Usa prefijos descriptivos:

| Prefijo   | Ejemplo                          |
|-----------|----------------------------------|
| `feat/`   | `feat/tutorial-onboarding`       |
| `fix/`    | `fix/embedding-retry-logic`      |
| `refactor/` | `refactor/gamification-engine` |
| `docs/`   | `docs/api-authentication`        |
| `chore/`  | `chore/update-dependencies`      |

## Primeros Pasos para Contribuir

Si no sabes por dónde empezar, prueba con:

- **Good First Issues** — Tareas etiquetadas como [`good-first-issue`](https://github.com/Axel-DaMage/Joidy/issues?q=is%3Aissue+is%3Aopen+label%3Agood-first-issue) — bugs pequeños, mejoras de documentación, tests
- **AGENTS.md** — Notas detalladas de arquitectura y desarrollo

## Estructura del Proyecto

```
joidy/
├── api/              # FastAPI (Python 3.12)
│   ├── main.py       # App FastAPI
│   ├── config.py     # Configuración Pydantic
│   ├── database.py   # SQLAlchemy + pgvector
│   ├── models/       # Modelos ORM
│   ├── routers/      # Endpoints API
│   ├── services/     # Lógica de negocio
│   ├── alembic/      # Migraciones
│   └── tests/        # Tests unitarios
├── frontend/          # SvelteKit + TypeScript
│   ├── src/
│   │   ├── routes/   # Páginas SvelteKit
│   │   └── lib/
│   │       ├── components/  # Componentes UI
│   │       ├── stores/      # Svelte stores
│   │       ├── api.ts       # Cliente API
│   │       └── utils/       # Utilidades
│   └── package.json
├── worker/            # Python asyncio
├── ai-service/        # FastAPI + Gemini
├── cli/               # CLI `joidy` (paquete Python; job `cli-tests` en CI)
├── docs/              # Documentación técnica (architecture.md, database.md, ...)
├── scripts/           # Tooling (lint.sh, joidy.sh, backups, release)
├── .github/           # Templates y CI
├── Makefile           # Comandos (Linux/Mac)
└── docker-compose.yml
```

## Convenciones de Código

### Python (Backend)

- **Nombrado**: `snake_case` para variables y funciones, `PascalCase` para clases
- **Type hints**: Obligatorios en servicios y routers
- **Docstrings**: Requeridos en funciones públicas de servicios
- **Imports**: Orden: stdlib → third-party → local

```python
# Correcto
from typing import Optional
from fastapi import APIRouter
from sqlalchemy.orm import Session

from api.services.gamification_engine import process_event

router = APIRouter()
```

### TypeScript / Svelte (Frontend)

- **Nombrado**: `camelCase` para variables, `PascalCase` para componentes
- **TypeScript**: Preferir tipos explícitos sobre `any`
- **Componentes**: `<script lang="ts">`, estilos en `<style>`
- **Stores**: Nombrar como `camelCase` (ej: `notes`, `gamification`)

```svelte
<script lang="ts">
  import { notes } from '$lib/stores/notes';
  import type { Note } from '$lib/api';

  export let note: Note;
</script>

<Card>{note.title}</Card>
```

### Licencia y Copyright (REUSE)

El repositorio cumple la especificación [REUSE](https://reuse.software/) (#1384) y CI lo verifica con `reuse lint` (`.github/workflows/reuse.yml`).

- **Archivos nuevos**: añade la cabecera SPDX como comentario al inicio del archivo (`#` en Python/shell/YAML/Dockerfile, `//` en TypeScript, `<!-- -->` en Svelte/HTML/Markdown):

<!-- REUSE-IgnoreStart -->
```python
# SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
# SPDX-License-Identifier: AGPL-3.0-or-later
```
<!-- REUSE-IgnoreEnd -->

- **Todo lo demás** (archivos existentes y formatos sin comentarios como JSON o imágenes) queda cubierto por la anotación global de [`REUSE.toml`](REUSE.toml); una cabecera en el archivo tiene prioridad sobre ella.
- **Contenido de terceros** (fuentes, iconos, código copiado): no lo declares como propio. Añade una entrada en `REUSE.toml` con su titular y licencia reales, y el texto de la licencia en `LICENSES/` (`reuse download <SPDX-ID>`).
- **Verificación local**: `pip install reuse && reuse lint` (o `pre-commit run reuse --all-files`).

## Guías de Estilo

### Python

| Regla | Estándar |
|-------|----------|
| Máx. línea | 100 caracteres |
| Indentación | 4 espacios |
| Strings | Comillas dobles |
| Coma trailing | Obligatoria en tuplas/listas multi-línea |
| Linter | `make lint` (ruff + mypy + bandit, paridad con CI) |

### Frontend

| Regla | Estándar |
|-------|----------|
| Máx. línea | 100 caracteres |
| Indentación | 2 espacios |
| CSS | Variables CSS personalizadas, no inline styles |
| Typecheck | `npm run check` (svelte-check) |
| Linter | `npm run lint` (eslint) |

El proyecto usa `.editorconfig` para mantener consistencia. La mayoria de editores lo soportan nativamente o mediante plugin.

## Commits

Usamos [Conventional Commits](https://www.conventionalcommits.org/):

```
<type>: <descripción corta>
```

Tipos: `feat:`, `fix:`, `refactor:`, `docs:`, `test:`, `chore:`, `style:`

```bash
feat: add tutorial onboarding component
fix: resolve embedding retry infinite loop
docs: update API authentication docs
test: add gamification engine edge cases
```

**Reglas:**
- Un cambio lógico por commit
- Mensajes en presente imperativo ("add", no "added")
- No mezclar cambios de código con cambios de formato
- **Firma cada commit con `git commit -s`** (trailer `Signed-off-by:`) — es un requisito del [DCO](#certificado-de-origen-del-desarrollador-dco) y la CI lo verifica en cada PR
- Para WIP usa `wip:` como prefijo y no hagas PR hasta que esté listo
- **Añade una entrada al `CHANGELOG.md`** en la sección `[Unreleased]` bajo la categoría correspondiente (Added/Changed/Fixed/Removed/Security)

## Testing

### Backend

Si trabajas sin Docker, instala `requirements-dev.txt` del servicio correspondiente (`requirements.txt` solo trae dependencias de runtime):

```bash
cd api && pip install -r requirements-dev.txt && pytest
```

Con Docker (la imagen dev incluye el tooling de test vía `INSTALL_DEV=true`):

```bash
make test-api
# Un solo test
docker compose -f docker-compose.yml -f docker-compose.dev.yml run --rm api \
  pytest tests/test_embedding_retry.py
```

### Frontend

```bash
cd frontend && npm run check   # svelte-check (tipos)
cd frontend && npm run test:run  # vitest (tests unitarios)
```

### Todos los tests

```bash
make test          # api + ai-service + worker + cli + frontend (todas las suites que CI exige)
make test-worker   # solo la suite del worker (coverage, igual que worker-tests.yml)
make test-cli      # solo la suite del CLI (venv aislado .venv-cli, igual que el job cli-tests)
make check         # puerta pre-PR única: lint + todos los tests + version-check + icon-check
```

**Directrices:**
- Escribe tests para código nuevo cuando sea práctico
- No rompas tests existentes
- Si arreglas un bug, considera añadir un test que lo cubra

## Pull Requests

### Antes de Abrir

1. Asegúrate de que tu fork está actualizado con `development`
2. Ejecuta la puerta pre-PR: `make check` (equivale a `make lint` + `make test`
   + verificación de versiones + frescura de iconos — cubre **todas** las
   suites que CI exige, incluidas worker y CLI)
3. Verifica que todos tus commits llevan `Signed-off-by:` (ver [DCO](#certificado-de-origen-del-desarrollador-dco))
4. Si tu cambio afecta la UI, incluye capturas (opcional pero útil). Súbelas al
   cuerpo del PR o guárdalas en una ubicación temporal/ignorada — **nunca** las
   dejes sueltas en la raíz del repo (`/*.png` está ignorado precisamente para
   evitar ese ruido)

### Proceso

1. Abre un Pull Request desde tu rama a `development`
2. Rellena el template describiendo:
   - Qué cambia y por qué
   - Qué issue resuelve (si aplica)
   - Cómo se probó
3. Un mantenedor revisará tu PR y puede pedir cambios
4. Una vez aprobado, se mergeará

### Consejos para una Revisión Rápida

- PRs pequeños y enfocados se revisan más rápido
- Explica el "por qué" detrás del cambio
- Responde a los comentarios de revisión
- Mantén el PR actualizado con `development`

## Contribuciones con Asistencia de IA

El uso de herramientas de IA (agentes de código como Devin, asistentes de autocompletado, etc.) está permitido, pero **la persona que envía la contribución es responsable de todo su contenido**. Reglas:

- **Revisión humana obligatoria:** lee y verifica todo el código generado por IA antes de enviarlo — comprueba que es correcto, seguro y que realmente resuelve el problema. Nunca pegues salida de una herramienta sin revisarla.
- **Firma DCO humana:** los commits llevan el trailer `Signed-off-by:` de la persona responsable (`git commit -s`), que certifica el DCO sobre todo el contenido del commit, incluido lo generado por IA. La firma la pone siempre la persona humana tras revisar; un agente nunca firma de forma autónoma.
- **Divulgación:** conserva los trailers de divulgación de IA en los commits (`Generated with ...`, `Co-Authored-By: ...`) y declara en la descripción del PR que la contribución usó asistencia de IA.
- **Sin código generado oculto:** no envíes código generado por IA sin divulgarlo; la autoría y la compatibilidad de licencia del resultado son responsabilidad del remitente.
- **Misma barra de calidad:** el código asistido por IA pasa exactamente la misma revisión, CI y tests que cualquier otra contribución — la asistencia no reduce los requisitos.
- **Licencias:** no pegues código proveniente de fuentes con licencias incompatibles con `AGPL-3.0-or-later` (las herramientas de IA pueden reproducir código con copyright o licencia de terceros); eres responsable de verificar la compatibilidad de licencias de todo lo que envías.

## Reportar Bugs

Usa la plantilla de bug report en GitHub (`.github/ISSUE_TEMPLATE/bug_report.yml`).

Incluye siempre:

- Versión del SO y navegador
- Pasos para reproducir
- Comportamiento esperado vs real
- Logs o capturas si están disponibles

**Importante:** Para bugs de seguridad, no abras un issue público. Sigue la [política de seguridad](SECURITY.md).

## Solicitar Funcionalidades

Usa la plantilla de feature request en GitHub (`.github/ISSUE_TEMPLATE/feature_request.yml`) o abre una discusión para ideas más abiertas.

## Corregir una Traducción

¿Viste un texto mal traducido, que falta o que suena poco natural? Repórtalo con la plantilla **Translation Report** (`.github/ISSUE_TEMPLATE/translation_report.yml`) — aplica las etiquetas `translation` e `i18n` automáticamente y pide el idioma, la clave o sección afectada, el texto actual, la corrección sugerida y una captura opcional.

- **Web:** Issues → *New issue* → *Translation Report*.
- **CLI:** `gh issue create` en modo interactivo ofrece la misma plantilla en su selector; también puedes abrir el issue directamente con `gh issue create --label translation --label i18n --title "[i18n] <resumen>"`.

Si prefieres enviar el arreglo tú mismo en un PR, edita `frontend/src/locales/<lang>/common.json` teniendo en cuenta:

- **Solo cambian valores, nunca claves.** `scripts/check_i18n.py` exige paridad exacta de claves entre todos los catálogos que comparten nombre de archivo — un PR que añada, quite o renombre una clave en un solo idioma falla en CI. Para claves nuevas sigue el flujo de [docs/I18N.md](docs/I18N.md).
- **Los placeholders `{var}` se conservan verbatim** — mismo nombre y mismas llaves (`{title}`, `{count}`), nunca traducidos (`{título}`).
- **Las categorías plurales ICU quedan intactas** — en `{count, plural, one {# nota} other {# notas}}` solo se traduce el texto interior; las categorías (`one`, `other`, …) son las mismas del mensaje original.
- Valida con `python3 scripts/check_i18n.py` antes de abrir el PR.

## Etiquetas y Triage de Issues

Los issues usan etiquetas canónicas en inglés:

- **Prioridad:** `priority:P0` (crítico), `priority:P1` (alto), `priority:P2` (medio), `priority:P3` (backlog)
- **Urgencia:** `urgency:critical`, `urgency:high`, `urgency:medium`, `urgency:low`, `urgency:backlog`

Las plantillas de issue piden prioridad y urgencia al reportar. Los formularios de GitHub no pueden aplicar etiquetas desde un campo, así que los mantenedores aplican las etiquetas `priority:*`/`urgency:*` durante el triage.

**Convención:** un issue abierto sin etiqueta `priority:*` se considera *pendiente de triage*, no un error — los mantenedores lo etiquetan al revisarlo.

## Reglas Importantes

1. **Nunca hagas commit de `.env`** — ya está en `.gitignore`
2. **Nunca hagas commit de `data/`** — ya está en `.gitignore`
3. **No incluyas API keys, tokens o secrets** en ningún archivo del repo
4. **Valida tipos** — ejecuta `npm run check` y `make test-api`
5. **Prueba localmente** — verifica que los servicios inicien antes del PR
6. **Mantén la raíz limpia** — capturas de verificación, artefactos de test y
   worktrees van fuera del árbol o en rutas ignoradas (`.worktrees/`,
   `.devin-worktrees/`, `.playwright-mcp/`). Si usas `git worktree`, elimínalos
   al terminar con `git worktree remove <ruta>` (o `git worktree prune` para
   limpiar registros obsoletos) y derriba sus stacks de prueba con
   `docker compose -p <proyecto> down -v` — nombra siempre los stacks de test con
   `-p`/`--project-name` para poder barrerlos después

## Ayuda

| Recurso | Dónde |
|---------|-------|
| Issues | [github.com/Axel-DaMage/Joidy/issues](https://github.com/Axel-DaMage/Joidy/issues) |
| Discusiones | [github.com/Axel-DaMage/Joidy/discussions](https://github.com/Axel-DaMage/Joidy/discussions) |
| AGENTS.md | Comandos de desarrollo y notas de arquitectura |
| API Docs | http://localhost:8000/docs (servicio corriendo) |
| Email | [d4mag3@duck.com](mailto:d4mag3@duck.com) |
