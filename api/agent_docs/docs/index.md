<p align="center">
  <img src="assets/joidy-mark.svg" alt="Joidy" width="72">
</p>

# Joidy - Documentación Completa

## Metadata

```yaml
project: Joidy
type: Sistema de Gestión del Conocimiento con Gamificación
version: 2.6.1
framework: Monorepo Docker
docs_version: 2.0
```

---

## Resumen

Joidy es un sistema personal de gestión del conocimiento que integra:
- Gestión de notas con sincronización del vault
- Grafo de conocimiento basado en tags y co-ocurrencias
- Sistema de objetivos con múltiples temporalidades
- Rachas personales con check-ins y freezes
- Gamificación con XP, niveles y evolución de planta
- IA para embeddings, clasificación y búsqueda semántica

---

## Índice de Documentación

### Documentación Principal

| # | Documento | Descripción |
|---|-----------|-------------|
| 1 | [Arquitectura](architecture.md) | Visión general del sistema, servicios, base de datos y comunicación |
| 2 | [API Reference](api.md) | Autenticación, índice de endpoints generado desde OpenAPI, códigos de respuesta |
| 3 | [Base de Datos](database.md) | Esquema de tablas, modelos ORM, migraciones, índices |
| 4 | [Frontend](frontend.md) | Rutas, componentes, stores, API client, estilos |
| 5 | [Worker](worker.md) | Vault watcher, daily writer, tareas asíncronas |
| 6 | [AI Service](ai-service.md) | Embeddings, clasificación, RAG, chat — multiproveedor (Gemini, OpenAI, Anthropic, Cohere, Ollama, OpenRouter) |
| 7 | [Configuración](configuration.md) | Variables de entorno, archivos de config |
| 8 | [Gamificación](gamification.md) | XP, niveles, rachas, planta, milestones |
| 9 | [Desarrollo](development.md) | Guía para desarrolladores |
| 10 | [Troubleshooting](troubleshooting.md) | Errores comunes y soluciones |

### Guías y Referencias

| # | Documento | Descripción |
|---|-----------|-------------|
| 11 | [Accesibilidad](A11Y.md) | Criterios WCAG 2.1 AA, patrones a11y aplicados en el frontend |
| 12 | [Internacionalización](I18N.md) | svelte-i18n: catálogos `locales/<lang>/common.json`, claves y cómo añadir idiomas |
| 13 | [Guía de Estilo](STYLE_GUIDE.md) | Convenciones de código para frontend y backend |
| 14 | [Monitoring](MONITORING.md) | Métricas Prometheus, endpoint `/metrics`, Grafana |
| 15 | [Comunidad](COMMUNITY.md) | Canales de participación, contribuciones, código de conducta |
| 16 | [Real-Time & Security](realtime-security.md) | WebSockets, error handling, rate limiting, seguridad |
| 17 | [Cumplimiento de Seguridad](security-compliance.md) | Autoevaluación CRA (UE 2024/2847) y EU AI Act, política de vulnerabilidades, gap assessment |
| 18 | [Desktop](desktop.md) | App de escritorio Tauri 2 (Linux/Windows), instalación, auto-actualización y firma |
| 19 | [Transparencia de IA](ai-transparency.md) | Qué datos salen del despliegue hacia cada proveedor de IA, cuándo y por qué (EU AI Act) |
| 20 | [Pipeline CI](ci-pipeline.md) | Política del pipeline de CI: workflows, gates, concurrencia |
| 21 | [Rollback de Release](rollback.md) | Runbook de backup pre-release y rollback de un release |
| 22 | [SBOM y Licencias](sbom.md) | SBOMs SPDX/CycloneDX y licencias de terceros publicados por release |
| 23 | [Marcas Registradas](TRADEMARKS.md) | Marcas de terceros mencionadas en la interfaz y su uso |
| 24 | [Canales de instalación](install-channels.md) | Docker/systemd, PWA y Desktop — modo residente, autostart, suspensión y cierre por canal |
| 25 | [Joidy Vault Format](vault-format.md) | Específación del formato del vault: frontmatter, secciones gestionadas, carpetas reservadas, `vault doctor` |
| 26 | [Importar desde Notion](import.md) | Importador de exports "Markdown & CSV" de Notion al vault |
| 27 | [Agent Skill Packs](agent-skills.md) | Packs de conocimiento del agente (vault/dominio/producto), endpoint `/agent/docs` y gate de drift (#2550) |
| 28 | [Share Tunnel](share-tunnel.md) | Ingress público solo-para-compartir (#2572): túnel efímero `*.trycloudflare.com`, whitelist de rutas y ciclo de vida |
| 29 | [Android](android.md) | Cliente Android: canal de distribución (GitHub Releases), sideload y comprobación de actualizaciones en la app |

### Architecture Decision Records

| # | Documento | Descripción |
|---|-----------|-------------|
| 27 | [ADRs](adr/README.md) | Índice de Architecture Decision Records |

---

## Quick Start

### Linux/Mac

```bash
make start
```

### Windows

```powershell
powershell -ExecutionPolicy Bypass -File scripts/start.ps1
```

---

## Servicios

| Servicio | Puerto | Framework | Descripción |
|----------|--------|-----------|-------------|
| Frontend | 3000 | SvelteKit | Interfaz de usuario |
| API | 8000 | FastAPI | Backend REST |
| AI Service | 8002 | FastAPI | Embeddings y clasificación |
| Worker | 8001 | Python asyncio | Tareas background |
| Yjs | 8003 | Node.js + Yjs | Edición colaborativa en tiempo real |

---

## Enlaces Útiles

| Recurso | URL |
|---------|-----|
| Web App | http://localhost:3000 |
| API Docs | http://localhost:8000/docs |
| GitHub | https://github.com/Axel-DaMage/joidy |

---

## Comandos de Desarrollo

```bash
# Iniciar
make dev

# Logs
make logs

# Detener
make stop

# Reiniciar desde cero
make dev-reset

# Verificar DB
make db-health
```