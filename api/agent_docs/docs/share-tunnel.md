<!--
SPDX-FileCopyrightText: 2026 Axel-DaMage
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Share Tunnel — ingress público solo-para-compartir (#2572, toggle runtime #2641)

**Estado:** toggle runtime en **Ajustes → Servicios** (off por defecto); `SHARE_TUNNEL_ENABLED` está **deprecado**.
**Audiencia:** operadores que quieren que los enlaces de notas compartidas funcionen desde internet.

Joidy ya puede crear enlaces públicos de notas (`POST /notes/{id}/shares`) pero en una instalación local (AUR, `make dev`, servidor doméstico tras CGNAT) esos enlaces no son alcanzables desde internet. El **share tunnel** lo resuelve con un *quick tunnel* de Cloudflare (`cloudflared tunnel --url`): conexión **solo saliente**, sin cuenta de Cloudflare, sin abrir puertos, con una URL efímera `https://<aleatorio>.trycloudflare.com` por sesión.

## Arquitectura

```
internet ── https ──> <rand>.trycloudflare.com ──> cloudflared (share-tunnel)
                                                        │ outbound-only
                                                        ▼
                                                  share-proxy (nginx :8080)
                                                  whitelist de rutas:
                                                    /shared/*        → frontend:3000
                                                    /_app/*, /fonts/*, /icons/*,
                                                    /favicon.png, /manifest.json,
                                                    /service-worker.js
                                                                     → frontend:3000
                                                    /yjs, /yjs/<sala> → yjs:8003 (WS)
                                                    todo lo demás    → 404
```

Componentes (ambos en `docker-compose.share-tunnel.yml`, sin puertos publicados en el host):

- **`share-proxy`** (`share-proxy/nginx.conf`, imagen `nginx:1.28-alpine` fijada por digest): único listener que cloudflared expone. Reenvía **únicamente** la superficie anónima de compartición y devuelve `404` a todo lo demás — ni login, ni `/notes`, ni `/ws`, ni `/health` de upstreams son alcanzables. Incluye `limit_conn`/`limit_req` conservadores y timeouts acotados.
- **`share-tunnel`** (`share-tunnel/`, imagen construida localmente con `cloudflared` fijado por versión): supervisor que consulta el flag runtime en la API (`GET /internal/share-tunnel/enabled`, `X-Internal-Secret`) y solo mantiene cloudflared corriendo mientras está activo — *fail-closed* ante cualquier error. Con el flag on, lanza el quick tunnel, extrae la URL asignada de la salida del proceso y la registra vía `POST /internal/share-tunnel/register`. Al apagarse el flag, al salir o recibir TERM, mata cloudflared y llama a `unregister`. Reintentos con el intervalo `TUNNEL_RESTART_DELAY` (5 s por defecto) y `restart: unless-stopped`. Ambos sidecars corren siempre (internos, ~coste cero); el flag DB gobierna solo el proceso del túnel.

Auto-configuración: al registrar la URL, la API escribe `public_url` con ella (guardando el valor anterior y restaurándolo al desregistrar), de modo que los **nuevos** `share_url` salen absolutos (`<túnel>/shared/<token>`) y `collab_ws_url` pasa a `wss://<túnel>/yjs` — mismo origen en 443, enrutado por path por el proxy.

## Superficie expuesta (lo que NO se expone)

La página compartida resuelve sus datos **server-side** (`frontend/src/routes/shared/[token]/+page.server.ts` llama a la API por la red interna de compose), por lo que **ninguna ruta de la API se publica**. El invitado solo puede pedir:

1. `GET /shared/<token>` + assets estáticos (frontend, sin auth — es la ruta pública de siempre).
2. `wss://<túnel>/yjs/<sala>?share_token=…` — el servidor yjs sigue verificando el share token en cada upgrade (`/internal/collab/notes/{id}/authorize`) y aplica su presupuesto de upgrades por IP (#2313).

El **share token sigue siendo la credencial**; la URL del túnel es solo alcanzabilidad, no un secreto.

## Habilitar / deshabilitar

Desde **Ajustes → Servicios** (botón *Enable public access*, con confirmación) o por CLI:

```bash
joidy share-tunnel enable --yes    # expone las páginas compartidas en segundos
joidy share-tunnel disable --yes   # apaga el túnel y restaura public_url
joidy share-tunnel status          # {enabled, url, registered_at, public_url, active, runtime}
```

El flag vive en `system_config` (`share_tunnel_enabled`) — no requiere `.env` ni reinicio: los dos sidecars ya corren con el stack (`joidy up` añade el overlay siempre) y el supervisor recoge el cambio en ~5 s. Con compose plano basta añadir el overlay una vez: `docker compose -f docker-compose.yml -f docker-compose.share-tunnel.yml up -d`.

**Deprecado:** `SHARE_TUNNEL_ENABLED=true` en `.env` ya no hace falta. Se respeta como *seed* de compatibilidad solo mientras el flag DB nunca se haya escrito (una instalación que lo tenía activo sigue con el túnel encendido hasta tocar el toggle una vez); `joidy up` muestra un aviso de deprecación si está definido.

Endpoints nuevos: `GET /share-tunnel/status`, `POST /share-tunnel/enable` y `POST /share-tunnel/disable` (auth); `GET /internal/share-tunnel/enabled`, `POST /internal/share-tunnel/register` y `POST /internal/share-tunnel/unregister` (internos, `X-Internal-Secret`; las URLs registradas se validan estrictamente: solo orígenes `https://*.trycloudflare.com` sin puerto/path/credenciales).

## Comportamiento efímero (documentado)

- Cada (re)inicio del túnel produce una **URL nueva**: `public_url` se reescribe y los enlaces creados con la URL anterior dejan de funcionar (el token sigue existiendo; lo que muere es la alcanzabilidad). Apagar y encender el toggle también produce una URL nueva.
- Al desregistrar (toggle off, stop del contenedor o `joidy down`) se restaura el `public_url` previo del operador; si el operador reconfiguró `public_url` a mano mientras el túnel corría, su valor se respeta.
- Mientras el túnel está caído, los enlaces compartidos abren la página con error — mismo estado "share unavailable" que una URL `public_url` inalcanzable.

## Seguridad

- **La URL del túnel no es una credencial** — los share tokens lo son. Comprometer la URL del túnel no expone nada que la whitelist del proxy no sirva ya.
- El registro de URL solo acepta `https://<host>.trycloudflare.com` por `X-Internal-Secret` en la red interna: un supervisor comprometido no puede redirigir `public_url` a un host arbitrario.
- `X-Forwarded-For` se propaga desde `Cf-Connecting-Ip` del edge de Cloudflare para logs/rate-limits upstream.
- CSP: el proxy marca peticiones tuneladas con `X-Share-Ingress` y `hooks.server.ts` añade el origen `wss://<túnel>` a `connect-src` (el WebSocket de colaboración es mismo-origen; necesario en engines donde `'self'` no cubre `wss:`).

## Limitaciones conocidas / trabajos futuros

- Al desactivar el flag el supervisor tarda hasta ~5 s en matar cloudflared (intervalo de poll); el `/share-tunnel/disable` ya restauró `public_url` en ese intervalo, así que los enlaces nuevos dejan de salir públicos de inmediato aunque el túnel viejo tarde unos segundos en morir.
- Las notas con imágenes `/uploads/*` siguen sin renderizar para invitados (requieren JWT) — sin cambios respecto a invitados en LAN.
- Guest UX offline: si el túnel está caído la página muestra el estado de error genérico; un estado específico "sharing unavailable" queda como mejora de UX menor.
