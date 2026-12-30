<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Canales de instalación y modo residente

## Metadata

```yaml
for: Usuarios que eligen cómo ejecutar Joidy + mantenedores
issue: '#2533'
stack: Docker Compose · PWA (service worker) · Tauri 2
```

Joidy existe en tres canales de distribución. Cada uno responde distinto a la
pregunta « ¿qué sigue activo cuando no estoy delante ? » — esta página resume
cómo cada canal se mantiene residente, cómo arranca solo, cómo se pone en
suspensión y cómo se apaga del todo.

## Matriz

| | **Docker** (clone, `install.sh`, AUR, Homebrew) | **PWA** (navegador) | **Desktop** (Tauri) |
|---|---|---|---|
| Qué sigue activo en segundo plano | Los 5 contenedores (frontend, api, ai-service, worker, yjs) | Solo el service worker (caché offline, push, sync) — el backend es un stack Docker o servidor remoto | Los procesos locales empaquetados (API, IA, worker, PGlite) junto a la ventana |
| Arranque automático | Unit `systemd --user` (`scripts/joidy.service`) instalada por `scripts/install-autostart.sh` | Aplicación en la pantalla de inicio / menú de apps del SO | Icono en la bandeja del sistema + arranque con el SO (según #2531) |
| Suspensión / ahorro | `joidy idle` : watchdog que duerme el stack tras inactividad | El navegador/SO congela la app — no consume nada cerrada | Cerrar la ventana → bandeja (servicios vivos, #2531) |
| Arranque antes del login | `loginctl enable-linger "$USER"` | n/a | n/a (app de escritorio) |
| Cierre completo | `joidy down` o `systemctl --user stop joidy` | Desinstalar/cerrar la app desde el navegador | Menú de la bandeja → « Salir » |

## Docker / systemd

El stack Docker es el canal « servidor » : los contenedores corren en segundo
plano independientemente de cualquier ventana o sesión gráfica.

### Arranque automático

```bash
bash scripts/install-autostart.sh          # instalar
bash scripts/install-autostart.sh --remove # quitar
```

El script instala `scripts/joidy.service` en `~/.config/systemd/user/`, escribe
`~/.config/joidy/path` hacia tu instalación, crea un drop-in `ReadWritePaths`
para los directorios no cubiertos por el sandbox del unit y hace lo posible por
activar *linger*.

- **`WantedBy=default.target`** : el servicio arranca al iniciar sesión.
- **`loginctl enable-linger "$USER"`** : el gestor `--user` corre sin sesión
  activa → Joidy arranca al encender la máquina, antes del primer login.
- `ExecStart` lanza `scripts/joidy_startup.sh` (espera el motor Docker y hace
  `joidy up`); `ExecStop` hace `joidy down`.

En instalación AUR el unit ya está instalado — el path se resuelve por
`/etc/joidy/path` en lugar de `~/.config/joidy/path`.

### Suspensión automática (idle watchdog)

```bash
joidy idle enable [--idle-hibernate-db]  # activar el watchdog
joidy idle status                        # estado + tiempo restante
joidy idle disable                       # detenerlo (servicios intactos)
joidy wake                               # despertar el stack ahora
```

El watcher (`joidy idle run`, también el `ExecStart` del unit opcional
`scripts/joidy-idle-watchdog.service`) sondea cada `JOIDY_IDLE_POLL_SECONDS`
(60 s por defecto) : conexiones TCP establecidas en los puertos publicados,
sesiones activas de PostgreSQL y cambios de archivos en el vault Obsidian. Tras
`JOIDY_IDLE_TIMEOUT` minutos sin actividad (15 por defecto, en `.env`), hace
`joidy sleep` y para además el frontend — el mayor consumidor de CPU inactivo.
postgres sigue arriba por seguridad salvo `--idle-hibernate-db`. Cualquier
actividad nueva restaura los servicios que estaban corriendo antes del sueño.

## PWA (aplicación web instalable)

La PWA es el canal « cliente ligero » : se instala desde el navegador sobre
cualquier stack Joidy accesible (Docker local, servidor remoto). **No incluye
backend** — sin servidor alcanzable solo muestra el caché offline.

### Instalación

- **Banner automático** : capturado por `beforeinstallprompt`
  (`frontend/src/lib/services/pwaPrompts.ts`), aparece a partir de la 2.ª
  visita y se puede descartar permanentemente.
- **Manual** : Settings → Application → « Instalar Joidy », disponible en
  cuanto el navegador ofrece un prompt de instalación (Chromium/Edge). En la
  app instalada, la sección muestra « instalada ». Firefox no implementa
  `beforeinstallprompt` → ni banner ni botón (instalación vía el menú del
  navegador si está disponible).
- El manifiesto (`frontend/src/routes/manifest.json/+server.ts`) declara
  `display: standalone`, iconos 192/512 + maskable y atajos (Notes, Goals).

### Comportamiento residente

El service worker (`frontend/src/service-worker/index.ts`, registrado solo en
producción) es el único « residente » del lado cliente :

- **Precaché + caché runtime limitada** → la app abre sin conexión.
- **Notificaciones push** (VAPID) + `notificationclick` → reabrir la app en la
  nota/el hilo concernido.
- **Background Sync** (`joidy-outbox-sync`) → el navegador reintenta la cola
  de escrituras pendientes cuando vuelve la red.
- **Actualización** : un banner « Nueva versión disponible » propone aplicar
  el nuevo SW (skipWaiting → recarga).

No hay daemon que instalar ni nada que arranque con el SO : el navegador gestiona
el ciclo de vida. Desinstalar se hace desde el navegador (menú de la app
instalada → « Desinstalar »).

## Desktop (Tauri)

El canal todo-en-uno : la app empaqueta el frontend, la API, el servicio de IA,
el worker y una base PGlite — arrancan y paran con la ventana. Ver
[desktop.md](desktop.md) para la instalación, la auto-actualización y la
sección **Bandeja del sistema y modo en segundo plano** (#2531) : cerrar la
ventana deja la app residente en la bandeja con los servicios vivos, y el menú
de la bandeja → « Salir » la apaga por completo.

También puede actuar de cliente remoto vía `JOIDY_SERVER_URL`, igual que la
PWA pero con el shell nativo.
