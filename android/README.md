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
