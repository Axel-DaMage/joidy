plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
    id("com.google.devtools.ksp")
}

/** Reads a value from a Gradle project property first, then from the
 *  environment — project properties win so local ~/.gradle/gradle.properties
 *  can pin a value while CI still overrides via -P. Blank counts as unset. */
fun propOrEnv(name: String): String? =
    (findProperty(name) as? String)?.takeIf { it.isNotBlank() }
        ?: System.getenv(name)?.takeIf { it.isNotBlank() }

// Versioning (#2776): overridable per build via -PjoidyVersionCode /
// -PjoidyVersionName (or the same keys in gradle.properties) so release builds
// can be stamped without editing this file. Bump process: android/README.md.
val joidyVersionCode = propOrEnv("joidyVersionCode")?.toIntOrNull() ?: 1
val joidyVersionName = propOrEnv("joidyVersionName") ?: "1.0.0"

// In-app update check (#2780): which GitHub repo the app polls for a newer
// APK. Overridable so forks/GHES installs can repoint without a source edit:
//   ./gradlew assembleRelease -PjoidyUpdateRepo=myfork/joidy \
//     -PjoidyUpdateApiBase=https://ghes.example.com/api/v3/
val joidyUpdateRepo = propOrEnv("joidyUpdateRepo") ?: "Axel-DaMage/joidy"
val joidyUpdateApiBase = propOrEnv("joidyUpdateApiBase") ?: "https://api.github.com/"

// Release signing (#2776): credentials live in ~/.gradle/gradle.properties or
// the environment — never in this repo. All four are required; when any is
// missing the release buildType stays unsigned (assembleRelease still runs
// minify/shrink and produces an unsigned APK for verification).
val releaseStoreFile = propOrEnv("JOIDY_ANDROID_KEYSTORE")
val releaseStorePassword = propOrEnv("JOIDY_ANDROID_KEYSTORE_PASSWORD")
val releaseKeyAlias = propOrEnv("JOIDY_ANDROID_KEY_ALIAS")
val releaseKeyPassword = propOrEnv("JOIDY_ANDROID_KEY_PASSWORD")
val releaseSigningConfigured = listOf(
    releaseStoreFile,
    releaseStorePassword,
    releaseKeyAlias,
    releaseKeyPassword,
).all { it != null }

android {
    namespace = "com.joidy.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.joidy.app"
        // API 23 floor: NotificationManager.setInterruptionFilter (real DND for
        // Focus Mode, #2735) and UsageStats both require API 23+.
        minSdk = 23
        targetSdk = 35
        versionCode = joidyVersionCode
        versionName = joidyVersionName

        // Exposed to the update checker (#2780). The JOIDY_ prefix keeps the
        // own-stamped copy unambiguous — BuildConfig.VERSION_NAME is legacy
        // surface we don't rely on.
        buildConfigField("int", "JOIDY_VERSION_CODE", "$joidyVersionCode")
        buildConfigField("String", "JOIDY_VERSION_NAME", "\"$joidyVersionName\"")
        buildConfigField("String", "JOIDY_UPDATE_REPO", "\"$joidyUpdateRepo\"")
        buildConfigField("String", "JOIDY_UPDATE_API_BASE", "\"$joidyUpdateApiBase\"")
    }

    signingConfigs {
        create("release") {
            if (releaseSigningConfigured) {
                storeFile = file(releaseStoreFile!!)
                storePassword = releaseStorePassword
                keyAlias = releaseKeyAlias
                keyPassword = releaseKeyPassword
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            if (releaseSigningConfigured) {
                signingConfig = signingConfigs.getByName("release")
            } else {
                logger.warn(
                    "JOIDY_ANDROID_KEYSTORE* not configured — release APK " +
                        "will be unsigned (see android/README.md).",
                )
            }
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }

    lint {
        // Pre-existing findings are snapshotted in lint-baseline.xml — only
        // NEW errors fail `lint` (same ratchet convention as the frontend
        // eslint-baseline). Regenerate deliberately, never as a bypass:
        // ./gradlew updateLintBaseline
        baseline = file("lint-baseline.xml")
        abortOnError = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlin {
        compilerOptions {
            jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17)
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }
}

ksp {
    // Room schema JSONs are committed under app/schemas/ so every entity
    // change is reviewable and migrations are diffable (#2794).
    arg("room.schemaLocation", "$projectDir/schemas")
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(composeBom)
    androidTestImplementation(composeBom)

    implementation("androidx.core:core-ktx:1.15.0")
    // Branded system splash, backported below API 31 (#2779).
    implementation("androidx.core:core-splashscreen:1.2.0")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")

    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-core")
    implementation("androidx.navigation:navigation-compose:2.8.5")

    // Server profiles — Preferences DataStore (see ProfileStore for the
    // DataStore-over-Room rationale).
    implementation("androidx.datastore:datastore-preferences:1.1.1")

    // Offline-first sync cache (#2794): Room is the local source of truth for
    // syncable entities + the ordered mutation queue. Small record stores
    // (profiles, tokens, settings) stay on Preferences DataStore — Room is
    // justified here by relational queries, Flow reads and schema versioning.
    implementation("androidx.room:room-runtime:2.7.2")
    implementation("androidx.room:room-ktx:2.7.2")
    ksp("androidx.room:room-compiler:2.7.2")

    // Networking — Retrofit + OkHttp + kotlinx.serialization. Retrofit chosen
    // over Ktor client: mature OkHttp Authenticator for the 401→refresh→retry
    // contract, first-class converter ecosystem, and the WebSocket/SSE paths
    // already ride OkHttp so a single engine is shared.
    implementation("com.squareup.retrofit2:retrofit:2.11.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("com.jakewharton.retrofit:retrofit2-kotlinx-serialization-converter:1.0.0")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")

    // Home-screen widgets (#2796): Glance renders the RemoteViews; no
    // WorkManager — refresh is event-driven (WS + app foreground) plus the
    // widget's own refresh action and the 30-min updatePeriodMillis floor.
    implementation("androidx.glance:glance-appwidget:1.2.0")

    // Biometric app lock (#2778) — BiometricPrompt with BIOMETRIC_STRONG +
    // DEVICE_CREDENTIAL fallback. The prompt API requires a FragmentActivity
    // host, so fragment is pinned explicitly rather than relying on the
    // biometric AAR's transitive copy.
    implementation("androidx.biometric:biometric:1.1.0")
    implementation("androidx.fragment:fragment-ktx:1.8.5")

    // QR pairing onboarding — CameraX preview/analysis + ML Kit barcode
    // scanning (the standard on-device QR pipeline, no extra permissions).
    implementation("androidx.camera:camera-core:1.4.0")
    implementation("androidx.camera:camera-camera2:1.4.0")
    implementation("androidx.camera:camera-lifecycle:1.4.0")
    implementation("androidx.camera:camera-view:1.4.0")
    implementation("com.google.mlkit:barcode-scanning:17.3.0")

    debugImplementation("androidx.compose.ui:ui-tooling")
    debugImplementation("androidx.compose.ui:ui-test-manifest")

    // Palette engine is pure JVM (ui/theme/Palette.kt has no Android deps) —
    // plain JUnit local tests, no Robolectric needed (#2797).
    testImplementation("junit:junit:4.13.2")
}
