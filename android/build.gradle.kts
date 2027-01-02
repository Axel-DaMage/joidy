// Top-level build file — plugin versions are declared once here; modules apply
// them without a version. Requires JDK 17 to run Gradle (AGP 8.x contract).
plugins {
    id("com.android.application") version "8.7.3" apply false
    id("org.jetbrains.kotlin.android") version "2.0.21" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.0.21" apply false
    id("org.jetbrains.kotlin.plugin.serialization") version "2.0.21" apply false
    // Room annotation processing (#2794) — KSP version is pinned to the Kotlin
    // version above (<kotlin>-<ksp> scheme).
    id("com.google.devtools.ksp") version "2.0.21-1.0.28" apply false
}
