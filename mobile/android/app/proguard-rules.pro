# SVCS Mobile R8 keep rules.
#
# History (0.3.0, 2026-08-16): the first minified release rendered a BLACK
# screen on the physical device - frames drew, nothing composed, no exception
# logged - because the kotlinx-serialization rules below were incomplete: the
# generated ...$$serializer classes and the generic Signature attribute were
# stripped, decoding silently produced defaulted/empty models, and the UI had
# nothing to draw. These are the complete rules, and 0.5.0 re-enables
# minification ONLY together with a physical-device verification pass.
# Author: Bloodawn (KheivenD), 2026-08-17 (R8 keep rules).

# Attributes serializers and reflective generics depend on.
-keepattributes *Annotation*, InnerClasses, Signature, EnclosingMethod

# kotlinx.serialization: keep the GENERATED serializer classes wholesale, the
# Companion fields they are reached through, and the serializer() factories.
-dontnote kotlinx.serialization.**
-keep,includedescriptorclasses class org.svcs.mobile.**$$serializer { *; }
-keepclassmembers class org.svcs.mobile.** {
    *** Companion;
}
-keepclasseswithmembers class org.svcs.mobile.** {
    kotlinx.serialization.KSerializer serializer(...);
}
-keepclassmembers class kotlinx.serialization.json.** {
    *** Companion;
}

# OkHttp ships these platform hints.
-dontwarn okhttp3.internal.platform.**
-dontwarn org.conscrypt.**
-dontwarn org.bouncycastle.**
-dontwarn org.openjsse.**

# Fall roadmap Phase 2 (Smart Compress): LiteRT's Java classes are reached
# from native code over JNI (libtensorflowlite_jni.so), which R8 can't see,
# so a minified build would strip what the .so calls back into and fail at
# the first Interpreter construction. Keep the whole runtime package.
# Author: Bloodawn (KheivenD), 2026-09-23 (1.0.0-beta release build).
-keep class org.tensorflow.lite.** { *; }
-dontwarn org.tensorflow.lite.**

# CompressionWorker is instantiated reflectively by WorkManager's default
# WorkerFactory via its (Context, WorkerParameters) constructor.
-keep class org.svcs.mobile.compress.CompressionWorker {
    public <init>(android.content.Context, androidx.work.WorkerParameters);
}

# Fall 4.3: UploadWorker, same reason. Without this a release/qa build would
# strip the constructor and every queued upload would fail to start.
-keep class org.svcs.mobile.upload.UploadWorker {
    public <init>(android.content.Context, androidx.work.WorkerParameters);
}

# Release builds drop informational and warning logs. Their text carries server
# addresses and error bodies, which should not reach a shared logcat.
-assumenosideeffects class android.util.Log {
    public static int v(...);
    public static int d(...);
    public static int i(...);
    public static int w(...);
}
