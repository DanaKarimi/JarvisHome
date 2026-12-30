# Keep OkHttp and AndroidX WorkManager classes intact
-dontwarn okhttp3.**
-dontwarn okio.**
-keep class com.jarvis.tabletbridge.worker.EventQueueWorker { *; }
