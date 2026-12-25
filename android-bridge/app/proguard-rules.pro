# Preserve source file and line numbers for readable stack traces
-keepattributes SourceFile,LineNumberTable

# Keep Activity entrypoints declared in AndroidManifest.xml
-keep class com.dailyreflection.bridge.MainActivity { *; }
-keep class com.dailyreflection.bridge.PermissionsRationaleActivity { *; }

# Keep Health Connect record/request classes referenced reflectively via KClass
-keep class androidx.health.connect.client.records.** { *; }
