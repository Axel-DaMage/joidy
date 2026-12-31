<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Joidy Desktop (Tauri 2)

## Metadata

```yaml
for: Usuarios de escritorio (Linux/Windows) y mantenedores
issue: '#1943'
stack: Tauri 2 (Rust) + WebView nativo del SO
```

Aplicación de escritorio nativa de Joidy. En una instalación normal empaqueta
el frontend, la API, el servicio de IA, el worker y una base de datos PGlite;
los inicia y detiene junto con la ventana. No requiere Docker ni una instalación
de Python o Node.js. También puede abrir un servidor Joidy remoto mediante
`JOIDY_SERVER_URL`.

- Linux: instaladores `.AppImage` y `.deb`
- Windows: instalador NSIS (`.exe`) y MSI (`.msi`)
- Usa el WebView del sistema (WebKitGTK en Linux, WebView2 en Windows)
- Auto-actualización firmada vía GitHub Releases (`tauri-plugin-updater`)

## Ejecución local

Al abrir por primera vez, la app crea su directorio de datos, genera secretos
locales e inicializa la base de datos. Los datos se mantienen entre
actualizaciones y se guardan fuera del directorio de instalación:

- Linux: `~/.local/share/com.joidy.app/joidy/`
- Windows: `%APPDATA%\com.joidy.app\joidy\`

La carpeta `database/` contiene PGlite; `vault/` es la carpeta administrada
para archivos generados, `uploads/` contiene adjuntos y `logs/` contiene los
registros de cada servicio.

Durante el arranque, la app muestra una pantalla de carga con una barra de
progreso (base de datos, servicio de IA, API, worker e interfaz) mientras los
servicios se inician en segundo plano; cuando todos están saludables, la
ventana navega a la app. En Windows los servicios se ejecutan ocultos — no se
abre ninguna ventana de consola. Si un servicio no logra arrancar, la
pantalla de carga muestra el motivo y los detalles quedan en `logs/`.

### Copia y restauración de datos

Para una copia íntegra compatible con cualquier servicio de la app:

1. Cierra Joidy por completo para que la base de datos se cierre limpiamente.
2. Copia la carpeta `joidy/` del directorio de datos a un almacenamiento seguro.
3. Para restaurar, cierra la app, reemplaza esa carpeta con la copia y vuelve a
   iniciar Joidy.

La carpeta incluye secretos de autenticación; protégela como información
privada. No copies solo `database/` si quieres conservar adjuntos y archivos
administrados.

La importación directa de una base de datos existente de PostgreSQL 16 no está
incluida todavía. El spike de PGlite informa PostgreSQL 19 y no demuestra una
migración de datos PG16; mantén la instalación Docker existente y su backup
hasta que la ruta de migración se publique y valide.

## Conectar a un servidor existente

Para usar la app como cliente remoto en lugar de iniciar servicios locales,
define `JOIDY_SERVER_URL`, por ejemplo:

```bash
JOIDY_SERVER_URL="http://192.168.1.10:3000" ./joidy_*.AppImage
```

> **Limitación conocida:** las capabilities solo conceden permisos de IPC
> (`core` + `updater`) a orígenes *loopback* (`localhost`, `127.0.0.1`,
> `[::1]`). Con un `JOIDY_SERVER_URL` remoto la ventana funciona igual, pero
> las funciones privilegiadas desde el frontend (p. ej. "Buscar
> actualizaciones" en Settings) no están disponibles.

## Bandeja del sistema

La app muestra un icono en la bandeja del sistema con un menú «Mostrar» /
«Cerrar Joidy» (#2531). En Settings → Escritorio, el interruptor «Mantener en
segundo plano» hace que cerrar la ventana la oculte en la bandeja en lugar de
salir — los servicios locales siguen corriendo. Está desactivado por defecto
y la preferencia persiste en `/user-settings/desktop`.

«Cerrar Joidy» desde la bandeja detiene todos los servicios empaquetados
antes de salir, igual que cerrar la ventana.

En Linux el icono requiere un host StatusNotifierItem/AppIndicator en el
escritorio: KDE Plasma, Cinnamon, XFCE y GNOME con la extensión AppIndicator
lo soportan. En GNOME sin extensión (o en WMs mínimas) la app no muestra
icono de bandeja y el interruptor no aparece — ocultar la ventana sin una
vía para recuperarla dejaría los servicios huérfanos, así que el cierre
sigue saliendo de la app. Al igual que el resto del IPC privilegiado, el
interruptor tampoco está disponible cuando `JOIDY_SERVER_URL` apunta a un
origen no loopback.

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
admin) o el `.msi`. WebView2 normalmente ya viene en Windows 10/11; si no está,
el instalador del runtime se obtiene desde Microsoft.

El instalador NSIS muestra el título «Joidy Wizard» mediante una plantilla
vendorizada (`desktop/src-tauri/nsis/main_template.nsi`, vía
`bundle.windows.nsis.template`): Tauri no tiene opción de config para el
título del instalador. El archivo documenta su procedencia (tauri-bundler) y
cómo re-sincronizarlo al actualizar la CLI de Tauri.

La firma Authenticode se aplica automáticamente cuando se configura el
certificado opcional de Windows en GitHub Actions. Sin ese secreto, los
instaladores siguen funcionando, pero SmartScreen puede mostrar una advertencia.
La firma del updater (minisign) es independiente de Authenticode.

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

## Bandeja del sistema y modo en segundo plano

Introducido por #2531 : Joidy Desktop puede vivir en la bandeja del sistema en
lugar de cerrarse con la ventana — los servicios locales (API, IA, worker,
base de datos) siguen activos y la app se reabre al instante.

El modo es **opt-in y está desactivado por defecto** : actívalo en
*Ajustes → Escritorio → « Mantener en segundo plano »*. Sin el
toggle, cerrar la ventana apaga la app con normalidad.

- **Cerrar la ventana** (con el modo activado) minimiza la app en la bandeja
  (comportamiento « cerrar hacia la bandeja ») sin detener los servicios.
- **Clic en el icono** reabre la ventana.
- **Salir por completo :** menú del icono de la bandeja → « Salir » — apaga
  los servicios y termina la app. Es la única forma de cerrar Joidy del todo
  cuando la bandeja está activa.

Notas por entorno de escritorio (Linux) :

- **KDE Plasma, Cinnamon, XFCE** — bandeja/StatusNotifier nativa, nada que
  instalar.
- **GNOME** — sin bandeja por defecto : instala la extensión
  « AppIndicator and KStatusNotifierItem Support »
  (extensions.gnome.org) para ver el icono. Sin ella, cerrar la ventana
  cierra la app directamente.
- **Entornos sin bandeja** (tiling WMs minimalistas, etc.) — el icono no
  aparece y cerrar la ventana apaga la app.

En Windows el icono va a la zona de notificación de la barra de tareas.

## Firmas de releases (secretos)

| Secreto (Settings → Secrets → Actions) | Contenido |
|---|---|
| `TAURI_SIGNING_PRIVATE_KEY` | Clave privada minisign del updater (salida de `npx tauri signer generate`) |
| `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | Password de la clave (puede estar vacía) |
| `WINDOWS_CERTIFICATE` | Certificado Authenticode `.pfx` codificado en base64; opcional |
| `WINDOWS_CERTIFICATE_PASSWORD` | Password del `.pfx`; requerido con el certificado |
| `GH_PAT` | Token fine-grained con `Contents: Read and write`, usado solo para adjuntar los artefactos a GitHub Releases |

- La **clave pública** vive commiteada en
  `desktop/src-tauri/tauri.conf.json` (`plugins.updater.pubkey`). Si se
  regenera el par de claves, hay que actualizar ese campo — y todas las
  installs previas dejan de poder actualizar (la firma no verifica).
- Sin `TAURI_SIGNING_PRIVATE_KEY` el workflow **falla** antes de compilar
  (#2315): un bundle sin clave publica un updater incapaz de verificar
  actualizaciones y no genera `latest.json`. La única excepción es un
  `workflow_dispatch` con `allow_unsigned=true` (smoke tests de pipeline);
  los eventos `release: [published]` siempre fallan en cerrado.
- En Windows, el workflow importa el PFX temporalmente y Tauri firma los
  artefactos Authenticode durante el build. Sin esos secretos, el build sigue
  siendo posible, pero Windows puede mostrar SmartScreen.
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
npm run build:runtime # Python 3.12 y Node.js >=22.19; empaqueta servicios locales
npx tauri dev          # usa el servidor web de desarrollo existente
JOIDY_DESKTOP_LOCAL=1 npx tauri dev # inicia el runtime local para desarrollo
npx tauri build        # produce bundles en src-tauri/target/release/bundle/
```

El runtime local requiere el build generado antes de `tauri build`. El workflow
de release y el gate de distribución ejecutan este paso automáticamente.

Validación local rápida (la misma que corre `dist-smoke.yml` en PRs que
tocan `desktop/**`): `cargo fmt --check`, `cargo check --locked`,
`cargo clippy -- -D warnings` dentro de `desktop/src-tauri/`.

La versión de la app (`tauri.conf.json`, `Cargo.toml`, `Cargo.lock`,
`package.json`) la gestiona `scripts/release_bump.sh` — **no** editarla a
mano; el gate `Version Consistency` de CI falla si difiere de `VERSION`.
