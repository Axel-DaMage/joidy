<!--
SPDX-FileCopyrightText: 2025 D4MAG3_WIZ4RD and contributors
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Joidy Android — instalación, distribución y actualización

## Metadata

```yaml
for: Usuarios que instalan la app Android + mantenedores que publican APKs
issue: '#2780'
stack: Kotlin · Jetpack Compose · GitHub Releases
```

El cliente Android (`android/`, paquete `com.joidy.app`) es un *companion* del
backend auto-alojado: no se distribuye por una tienda todavía. Esta página
documenta el canal de distribución elegido, cómo instalar y cómo funciona la
comprobación de actualizaciones integrada.

## Canal de distribución: GitHub Releases (sideload)

**Decisión:** el canal a corto plazo es **APK firmado adjunto a los GitHub
Releases** del repositorio. Razones:

- La app habla con un servidor auto-alojado — su audiencia ya instala Joidy
  desde GitHub; el APK vive junto a los demás artefactos del release.
- Cero infraestructura nueva ni dependencia del backend: la comprobación de
  versión lee la API pública de GitHub, no el servidor del usuario.
- Reproducible y auditable: cada APK viaja con su tag, notas y checksums.

## Instalación (sideload)

1. Descarga el `.apk` del release más reciente en
   `https://github.com/Axel-DaMage/joidy/releases` (o desde el diálogo de
   actualización dentro de la app).
2. Al abrirlo, Android pide autorizar « instalar apps de orígenes
   desconocidos » para el navegador/gestor de descargas — es el flujo normal
   de sideload, concedido una vez por app de origen.
3. Android verifica la firma: las actualizaciones solo instalan si el APK
   nuevo está firmado con la misma clave que el instalado. Una app instalada
   con *debug key* no se actualiza con un APK de release — desinstala antes
   (se pierden los datos locales: perfiles y sesión hay que reemparejar).

Requisito mínimo: Android 6.0 (API 23). Ver `android/README.md` para compilar
el APK desde fuente.

## Comprobación de actualizaciones en la app

- Al abrir la app (una vez por sesión), se consulta
  `GET /repos/{owner}/{repo}/releases/latest` en `api.github.com`.
- **Solo cuenta un release que adjunte un asset `.apk`.** Los releases de hoy
  son solo-desktop (AppImage/deb/exe/msi) y su tag (`v2.x.y`) no comparte el
  esquema de `versionName` de Android (`1.x.y`) — sin APK no hay nada a lo que
  actualizar y no se muestra nada.
- La versión candidata se extrae del nombre del asset (`Joidy_1.1.0_*.apk`)
  con fallback al `tag_name`; se compara numéricamente contra el
  `versionName` instalado.
- Si hay versión nueva → diálogo no intrusivo: versión instalada vs. nueva,
  extracto de notas, « Descargar APK » (abre la URL del asset en el
  navegador — Android gestiona la descarga y el prompt de orígenes
  desconocidos) y « Más tarde ». Checkbox opcional: « no recordar para esta
  versión ».
- Aceleración: una llamada remota cada 24 h como máximo (persistido en
  DataStore); los fallos de red también pueblan el sello de tiempo — el check
  nunca bloquea el arranque ni martillea GitHub.
- **Sin `REQUEST_INSTALL_PACKAGES`:** la app nunca instala el APK ella misma;
  delega en el navegador + instalador del sistema, así que el permiso no se
  declara.
- Reconfigurable por build: `-PjoidyUpdateRepo=owner/repo` y
  `-PjoidyUpdateApiBase=https://ghes.ejemplo/api/v3/` (forks / GHES).

## Alternativas evaluadas

| Canal | Estado | Notas |
|---|---|---|
| **Play Store** | Futuro | Requiere cuenta de desarrollador (pago único ~25 USD), revisión de Google, y exige AAB firmado con Play App Signing. Aporta auto-update real y distribución masiva — a evaluar cuando el MVP madure. |
| **F-Droid** | Posible | Encaja con AGPL v3 y el público self-hosted. Exige build reproducible desde fuente y revisión manual del equipo F-Droid (semanas). Sin coste. Candidato natural como segundo canal. |
| **Obtainium / RSS** | Compatible gratis | Obtainium ya puede seguir los GitHub Releases — funciona hoy sin trabajo extra; mencionarlo como opción avanzada. |
| **API propia `/version`** | Descartado | La API no expone versión de app y el usuario puede apuntar a cualquier servidor — la fuente de verdad del artefacto es el release, no el backend. |

## Publicar un APK (mantenedores)

El pipeline está automatizado en `.github/workflows/android-release.yml`
(#2791). Dos caminos equivalentes:

1. **Tag:** `git tag android-vX.Y.Z && git push origin android-vX.Y.Z` — el
   workflow compila el APK firmado, lo verifica con `apksigner` y lo adjunta
   al release como `Joidy_X.Y.Z_android.apk` (+ `.sha256`), creando el
   release si no existe.
2. **Dispatch manual:** Actions → *Android Release* → `workflow_dispatch`
   con `version_name` (`X.Y.Z`); el tag `android-vX.Y.Z` se crea sobre el
   commit despachado. `version_code` permite sobreescribir el derivado y
   `prerelease` marca el release (los pre-releases no activan el check de
   actualización).

El `versionCode` se deriva automáticamente como `major*10000 + minor*100 +
patch` (minor y patch deben mantenerse ≤ 99); el `versionName` sale del tag
o del input. El check en la app detecta la versión por el nombre del asset
en el siguiente ciclo de 24 h.

### Secretos requeridos (Settings → Secrets → Actions)

| Secreto | Contenido |
|---|---|
| `JOIDY_ANDROID_KEYSTORE` | keystore de release en base64: `base64 -w0 ~/joidy-release.keystore` |
| `JOIDY_ANDROID_KEYSTORE_PASSWORD` | contraseña del keystore |
| `JOIDY_ANDROID_KEY_ALIAS` | alias de la clave (p. ej. `joidy`) |
| `JOIDY_ANDROID_KEY_PASSWORD` | contraseña de la clave |

Los cuatro son obligatorios para build firmado; un conjunto parcial cuenta
como ausente. El keystore se genera una sola vez con `keytool -genkeypair`
(ver « Signing » en `android/README.md`) y **nunca se commitea**.

### Política fail-closed

Un push de tag sin los secretos completos **falla antes de compilar** — un
APK sin firmar no puede actualizar instalaciones firmadas (Android exige
continuidad de firma). La única excepción es `workflow_dispatch` con
`allow_unsigned: true` (smoke test del pipeline): produce
`Joidy_X.Y.Z_android-unsigned.apk` adjunto a un release **borrador**
`android-vX.Y.Z-unsigned`. Los borradores son invisibles para
`/releases/latest`, así que el update checker nunca los ve — no publicar
ese borrador.

### Publicación manual (fallback)

Si el pipeline no está disponible, el proceso manual sigue siendo:

1. Bump `joidyVersionCode` (entero monotónico) y `joidyVersionName` (semver) —
   ver « Versioning » en `android/README.md`.
2. `assembleRelease -PjoidyVersionCode=N -PjoidyVersionName=X.Y.Z` con el
   keystore de release configurado.
3. Adjunta el APK al release de GitHub con un nombre que incluya la versión
   (p. ej. `Joidy_X.Y.Z_android.apk`).
