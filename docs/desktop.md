<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Joidy Desktop (Tauri 2)

## Metadata

```yaml
for: Usuarios de escritorio (Linux/Windows) y mantenedores
issue: '#1911'
stack: Tauri 2 (Rust) + WebView nativo del SO
```

Shell de escritorio nativo para Joidy: una ventana dedicada sin chrome de
navegador que carga el frontend de un **servidor Joidy ya en ejecución**.
Es un cliente delgado — **no empaqueta el backend** —, así que el stack
Docker (`joidy up`) debe estar corriendo, localmente o en otra máquina.

- Linux: instaladores `.AppImage` y `.deb`
- Windows: instalador NSIS (`.exe`) y MSI (`.msi`)
- Tamaño del instalador: ~5–15 MB (vs. ~150 MB+ de Electron); usa el WebView
  del sistema (WebKitGTK en Linux, WebView2 en Windows)
- Auto-actualización firmada vía GitHub Releases (`tauri-plugin-updater`)

## Requisito: el stack Docker

La app es solo la ventana. Antes de abrirla necesitas un servidor Joidy:

```bash
joidy up        # o: docker compose up -d  →  http://localhost:3000
```

Por defecto la ventana carga `http://localhost:3000`. Para apuntar a otra
instalación (LAN, servidor remoto) define `JOIDY_SERVER_URL`:

```bash
JOIDY_SERVER_URL="http://192.168.1.10:3000" ./joidy_*.AppImage
```

> **Limitación conocida:** las capabilities solo conceden permisos de IPC
> (`core` + `updater`) a orígenes *loopback* (`localhost`, `127.0.0.1`,
> `[::1]`). Con un `JOIDY_SERVER_URL` remoto la ventana funciona igual, pero
> las funciones privilegiadas desde el frontend (p. ej. "Buscar
> actualizaciones" en Settings) no están disponibles.

## Instalación

Descarga el artefacto de tu plataforma desde
[GitHub Releases](https://github.com/Axel-DaMage/joidy/releases).

### Linux

```bash
# AppImage — sin instalación
chmod +x Joidy_*.AppImage && ./Joidy_*.AppImage

# Debian/Ubuntu
sudo dpkg -i Joidy_*_amd64.deb
```

La `.deb` requiere `libwebkit2gtk-4.1` (presente en Ubuntu 22.04+ / Debian 12+).
En AppImage el WebView también viene del sistema — no es un Chromium empaquetado.

### Windows

Ejecuta `Joidy_*_x64-setup.exe` (NSIS, instalación por usuario, no requiere
admin) o el `.msi`.

> **SmartScreen:** los instaladores no llevan firma de código Authenticode —
> Windows mostrará "Windows protected your PC / Windows protegió su equipo".
> Es el comportamiento esperado para binarios sin certificado EV/OV: pulsa
> *More info → Run anyway*. La firma del *updater* (minisign) es
> independiente de esto y sí está activa.

## Auto-actualización

`tauri-plugin-updater` consulta el manifiesto
`releases/latest/download/latest.json`, que `desktop-release.yml` genera y
sube en cada release (artifacts `.sig` + `latest.json` cuando hay clave de
firma). Desde la app, Settings muestra la versión actual y "Check for
updates"; la actualización se instala con un clic y relanza la app.

**Limitación con pre-releases:** GitHub `releases/latest` solo apunta a la
última release *estable* — las pre-releases (`vX.Y.Z-beta.N`) nunca son
`latest`, así que una build de pre-release no se auto-actualiza hasta que
exista una release estable más nueva. El updater tampoco instala "hacia
adelante" a una pre-release (el manifiesto `latest.json` las ignora por
diseño del endpoint). Esto es una limitación conocida de GitHub Releases,
no del plugin.

## Firma y mantenimiento (secretos)

| Secreto (Settings → Secrets → Actions) | Contenido |
|---|---|
| `TAURI_SIGNING_PRIVATE_KEY` | Clave privada minisign del updater (salida de `npx tauri signer generate`) |
| `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | Password de la clave (puede estar vacía) |
| `GH_PAT` | Token fine-grained con `Contents: Read and write`, usado solo para adjuntar los artefactos a GitHub Releases |

- La **clave pública** vive commiteada en
  `desktop/src-tauri/tauri.conf.json` (`plugins.updater.pubkey`). Si se
  regenera el par de claves, hay que actualizar ese campo — y todas las
  installs previas dejan de poder actualizar (la firma no verifica).
- Sin `TAURI_SIGNING_PRIVATE_KEY` el workflow compila y sube instaladores
  **sin firmar** y no genera `latest.json` (avisa con `::warning::`); los
  instaladores funcionan pero el updater no.
- `desktop-release.yml` corre en `release: [published]` +
  `workflow_dispatch` (matriz `ubuntu-latest`/`windows-latest`, acciones
  fijadas por SHA). Nunca en `pull_request` — consume secretos.
- El permiso de `GITHUB_TOKEN` del job es de solo lectura; `GH_PAT` permite
  al action fijado subir los artefactos sin ampliar ese permiso.

## Desarrollo

```bash
# Prerequisitos Linux (Debian/Ubuntu)
sudo apt-get install -y libwebkit2gtk-4.1-dev libjavascriptcoregtk-4.1-dev \
  libsoup-3.0-dev libappindicator3-dev librsvg2-dev patchelf

cd desktop
npm ci
npx tauri dev      # hot-reload contra el frontend en :3000
npx tauri build    # produce bundles en src-tauri/target/release/bundle/
```

Validación local rápida (la misma que corre `dist-smoke.yml` en PRs que
tocan `desktop/**`): `cargo fmt --check`, `cargo check --locked`,
`cargo clippy -- -D warnings` dentro de `desktop/src-tauri/`.

La versión de la app (`tauri.conf.json`, `Cargo.toml`, `Cargo.lock`,
`package.json`) la gestiona `scripts/release_bump.sh` — **no** editarla a
mano; el gate `Version Consistency` de CI falla si difiere de `VERSION`.
