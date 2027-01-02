# ── Joidy Android — R8/ProGuard rules (release only, #2776) ──────────────────
# Keep surface is intentionally narrow: app DTOs + serializer plumbing are
# kept explicitly; every library below ships its own consumer ProGuard rules
# inside the AAR (OkHttp, Retrofit converter, CameraX, ML Kit, DataStore,
# Compose BOM), so only the gaps R8 cannot infer need rules here.

# Reflection/annotation metadata several libs rely on (Retrofit reads
# @GET/@POST at runtime; kotlinx.serialization reads generated signatures).
-keepattributes *Annotation*, Signature, InnerClasses, EnclosingMethod, Exceptions

# ── App DTOs + Retrofit service interfaces ────────────────────────────────────
# All wire models (@Serializable data classes) and the Retrofit interfaces
# (JoidyApi, AuthApi) live under com.joidy.app.net — keep them whole so field
# names and method annotations survive obfuscation.
-keep class com.joidy.app.net.** { *; }

# ── kotlinx.serialization (compile-time plugin, runtime serializer lookup) ────
# Serializable classes live in com.joidy.app.net (Dto.kt) and
# com.joidy.app.data (ServerProfile). R8 full mode strips the synthetic
# serializer plumbing unless told otherwise:
#
# 1. `Companion` fields: serializer lookup goes through the companion object.
-keepclassmembers class com.joidy.app.** {
    *** Companion;
}
# 2. `serializer()` factory methods on serializable classes and companions.
-keepclasseswithmembers class com.joidy.app.** {
    kotlinx.serialization.KSerializer serializer(...);
}
# 3. The synthetic `Foo$$serializer` classes + their SerialDescriptor.
-keep,includedescriptorclasses class com.joidy.app.**$$serializer { *; }
-keepclassmembers class com.joidy.app.**$$serializer {
    kotlinx.serialization.descriptors.SerialDescriptor descriptor;
}
-dontnote kotlinx.serialization.**

# ── Retrofit ─────────────────────────────────────────────────────────────────
# Retrofit inspects interface method annotations via reflection at runtime.
# (The interfaces themselves are already covered by the net.** keep above;
# this guards any future interface outside that package.)
-keep,allowobfuscation interface retrofit2.Call
-keepclassmembers,allowshrinking,allowobfuscation interface * {
    @retrofit2.http.* <methods>;
}
-dontwarn retrofit2.KotlinExtensions
-dontwarn retrofit2.KotlinExtensions$*

# ── OkHttp / Okio ────────────────────────────────────────────────────────────
# Optional platform integrations (Conscrypt, JSSE, BouncyCastle, OpenJSSE,
# Android internal APIs) are probed reflectively and absent by design.
-dontwarn okhttp3.**
-dontwarn okio.**
-dontwarn javax.annotation.**
-dontwarn org.conscrypt.**
-dontwarn org.bouncycastle.**
-dontwarn org.openjsse.**
-dontwarn com.google.android.gms.org.conscrypt.**
-dontwarn org.codehaus.mojo.animal_sniffer.*

# ── Kotlin / Compose ─────────────────────────────────────────────────────────
# Kotlin metadata is stripped by R8 full mode; nothing here reflects on it.
-dontwarn kotlin.**
-dontwarn kotlinx.**
-dontnote kotlin.**

# Compose ships comprehensive consumer rules (androidx.compose.* AARs); no
# extra keeps needed. ML Kit barcode scanning likewise bundles its rules —
# the model is downloaded via Google Play services, not reflected by name.
