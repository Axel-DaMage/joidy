# The release build does not minify yet (isMinifyEnabled = false); rules kept
# here so enabling R8 later is a one-line change.
-keepattributes *Annotation*, Signature
-keep class com.joidy.app.net.** { *; }
