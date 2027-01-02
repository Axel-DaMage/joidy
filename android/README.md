# Joidy Android Companion

Kotlin + Jetpack Compose client (`com.joidy.app`) for the Joidy backend —
thin-client MVP: auth + pairing, Today dashboard, quick capture, focus mode,
timers, AI chat. minSdk 23, targetSdk 35.

## Build

Requires JDK 17 and the Android SDK. Point Gradle at the SDK via
`local.properties` (gitignored) or `ANDROID_HOME`:

```properties
# android/local.properties
sdk.dir=/path/to/Android/Sdk
```

```bash
cd android
./gradlew assembleDebug     # debug APK — signed with the default debug key
./gradlew assembleRelease   # release APK — R8-minified + resource-shrunk
```

Outputs land in `app/build/outputs/apk/{debug,release}/`.

## Release build (#2776)

`release` runs R8 in full mode (`isMinifyEnabled` + `isShrinkResources`); keep
rules live in `app/proguard-rules.pro` and cover kotlinx.serialization
serializer plumbing, the `com.joidy.app.net.**` DTOs/Retrofit interfaces, and
the reflection probes of the libs actually in the dependency tree. Library
consumer rules (OkHttp, Compose, CameraX, ML Kit, DataStore) ship inside their
AARs — do not duplicate them here. `lintVitalRelease` runs as part of
`assembleRelease`, so a lint error fails the build.

## Signing

Release signing is **env-gated** — no secrets in the repo. The `release`
signing config activates only when all four values are present; otherwise the
build produces `app-release-unsigned.apk` (still fully minified, for CI
verification).

Configure in `~/.gradle/gradle.properties` (user-global, never committed):

```properties
JOIDY_ANDROID_KEYSTORE=/abs/path/to/joidy-release.keystore
JOIDY_ANDROID_KEYSTORE_PASSWORD=<store password>
JOIDY_ANDROID_KEY_ALIAS=<key alias>
JOIDY_ANDROID_KEY_PASSWORD=<key password>
```

or as environment variables of the same names (project/`-P` properties take
precedence over env). CI should inject them as secrets, not files.

Generate the upload key once per release identity:

```bash
keytool -genkeypair -v \
  -keystore ~/joidy-release.keystore -alias joidy \
  -keyalg RSA -keysize 4096 -validity 10000
```

Keep the keystore backed up outside the repo — losing it orphans every
installed release.

## Versioning

`versionCode`/`versionName` come from the `joidyVersionCode` /
`joidyVersionName` Gradle properties (defaults `1` / `"1.0.0"`):

```bash
./gradlew assembleRelease -PjoidyVersionCode=2 -PjoidyVersionName=1.0.1
```

Bump process for a release:

1. Increment `joidyVersionName` (semver; the user-facing version).
2. Increment `joidyVersionCode` (monotonic integer — every upload/sideload
   must be strictly greater than the previous one).
3. Stamp the build via `-P` flags (or `gradle.properties`) and record the pair
   in the release notes/tag — no source edit needed.

## Install

```bash
adb install -r app/build/outputs/apk/debug/app-debug.apk
# release: only installable when signed (Android refuses unsigned APKs)
```

## Distribution & in-app updates (#2780)

Near-term channel: **signed APK attached to GitHub Releases** (sideload).
Full rationale + Play Store / F-Droid evaluation: `docs/android.md`.

At startup (once per session, remote call throttled to 24h in DataStore) the
app queries `GET <apiBase>/repos/<owner>/<repo>/releases/latest` and prompts
only when the release carries an `.apk` asset whose version — parsed from the
asset filename, falling back to `tag_name` — is newer than the installed
`versionName`. Desktop-only releases carry no APK and are ignored, so the
project tag scheme never false-positives.

"Download APK" opens the asset URL in the browser via `ACTION_VIEW`; the
download and the unknown-sources prompt belong to Android, so
`REQUEST_INSTALL_PACKAGES` is deliberately **not** declared.

Build-time overrides (forks / GitHub Enterprise):

```bash
./gradlew assembleRelease \
  -PjoidyUpdateRepo=myfork/joidy \
  -PjoidyUpdateApiBase=https://ghes.example.com/api/v3/
```

Shipping an update: stamp the build (`-PjoidyVersionCode`/`-PjoidyVersionName`,
see Versioning) and attach the APK to the release with a filename containing
the version — e.g. `Joidy_1.1.0_android.apk`.

## Release pipeline (#2791)

`.github/workflows/android-release.yml` automates the whole flow — it is the
canonical way to ship an APK:

- **Tag trigger:** push `android-vX.Y.Z` (e.g. `git tag android-v1.2.3 && git
  push origin android-v1.2.3`). The workflow builds a signed APK, verifies it
  with `apksigner`, and attaches `Joidy_X.Y.Z_android.apk` (+ `.sha256`) to a
  release of the same tag — creating the release if needed, clobbering the
  asset if the release already exists.
- **Manual trigger:** Actions → *Android Release* → `workflow_dispatch` with
  `version_name` (e.g. `1.2.3`); the `android-v<version>` tag is created on
  the dispatched commit. `version_code` overrides the derived value;
  `prerelease` marks the release (UpdateChecker ignores pre-releases).
- **versionCode:** derived automatically as `major*10000 + minor*100 + patch`
  (minor and patch must stay ≤ 99); pass `version_code` to override. It only
  has to be strictly greater than the previous release's code.
- **Signing (fail-closed):** tag pushes without complete signing secrets
  abort before building — a signed install can never update to an unsigned
  APK. The only escape hatch is `workflow_dispatch` with
  `allow_unsigned: true`, which uploads `Joidy_X.Y.Z_android-unsigned.apk` to
  a **draft** release `android-vX.Y.Z-unsigned` (drafts are invisible to
  `/releases/latest`, so the update checker never sees them — do not publish
  that draft).

### Maintainer secrets (repo Settings → Secrets and variables → Actions)

| Secret | Content |
|---|---|
| `JOIDY_ANDROID_KEYSTORE` | base64 of the release keystore: `base64 -w0 ~/joidy-release.keystore` |
| `JOIDY_ANDROID_KEYSTORE_PASSWORD` | keystore store password |
| `JOIDY_ANDROID_KEY_ALIAS` | key alias (e.g. `joidy`) |
| `JOIDY_ANDROID_KEY_PASSWORD` | key password |

All four are required for a signed build; a partial set is treated as
missing. Upload with `gh secret set <NAME>` — the keystore itself is never
committed anywhere.
