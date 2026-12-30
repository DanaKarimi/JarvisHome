package com.jarvis.tabletbridge.service

import android.app.Notification
import android.content.pm.PackageManager
import android.os.Build
import android.os.SystemClock
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import com.jarvis.tabletbridge.storage.BridgeConfigStore
import com.jarvis.tabletbridge.storage.NotificationPayload
import com.jarvis.tabletbridge.storage.PendingEventQueue
import com.jarvis.tabletbridge.network.NotificationApiClient
import com.jarvis.tabletbridge.network.SendResult
import com.jarvis.tabletbridge.worker.EventQueueWorker
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import java.time.Instant
import java.util.concurrent.ConcurrentHashMap

/**
 * Privacy-first Android `NotificationListenerService`.
 *
 * Guarantees:
 * - Strict opt-in package allowlist: notifications from ANY package not explicitly added
 *   by the user in `BridgeConfigStore` are immediately dropped before reading extras.
 * - Default allowlist is EMPTY. Messaging, SMS, email, and banking apps are never read or sent.
 * - Deduplicates identical `(package_name, title, body)` alerts within a 3-second window.
 * - Persists failed uploads in `PendingEventQueue` and schedules `EventQueueWorker`.
 */
class JarvisNotificationListenerService : NotificationListenerService() {

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val apiClient = NotificationApiClient()
    private val recentFingerprints = ConcurrentHashMap<String, Long>()

    private lateinit var configStore: BridgeConfigStore
    private lateinit var eventQueue: PendingEventQueue

    override fun onCreate() {
        super.onCreate()
        configStore = BridgeConfigStore(applicationContext)
        eventQueue = PendingEventQueue(applicationContext)
    }

    override fun onListenerConnected() {
        super.onListenerConnected()
        configStore.setLastStatus("Listener connected (${configStore.getPackageAllowlist().size} allowed app(s))")
        if (eventQueue.size() > 0) {
            EventQueueWorker.enqueueFlush(applicationContext)
        }
    }

    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        if (sbn == null) return
        val pkgName = sbn.packageName?.trim()?.lowercase().orEmpty()
        if (pkgName.isEmpty() || pkgName == packageName) return

        // Strictly enforce opt-in allowlist BEFORE reading notification title/body extras.
        val allowlist = configStore.getPackageAllowlist()
        if (allowlist.isEmpty() || pkgName !in allowlist) {
            return
        }

        val extras = sbn.notification?.extras ?: return
        val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString()?.trim().orEmpty()
        val bodyText = (
            extras.getCharSequence(Notification.EXTRA_BIG_TEXT)
                ?: extras.getCharSequence(Notification.EXTRA_TEXT)
            )?.toString()?.trim().orEmpty()

        if (title.isEmpty() && bodyText.isEmpty()) return

        if (isDuplicateWithinWindow("$pkgName|$title|$bodyText")) {
            return
        }

        val appLabel = resolveAppLabel(pkgName)
        val payload = NotificationPayload(
            packageName = pkgName,
            appName = appLabel,
            title = title,
            body = bodyText,
            timestamp = Instant.ofEpochMilli(sbn.postTime).toString(),
        )
        val payloadJson = payload.toJsonString()
        val serverUrl = configStore.getServerBaseUrl()
        val token = configStore.getDeviceToken()

        serviceScope.launch {
            if (serverUrl.isEmpty() || token.isEmpty()) {
                eventQueue.enqueue(payloadJson)
                configStore.setLastStatus("Queued (${eventQueue.size()}): configure server URL/token")
                return@launch
            }
            when (val res = apiClient.send(serverUrl, token, payloadJson)) {
                is SendResult.Success -> {
                    configStore.setLastStatus("Delivered ${appLabel} (HTTP ${res.code})")
                    if (eventQueue.size() > 0) {
                        EventQueueWorker.enqueueFlush(applicationContext)
                    }
                }
                is SendResult.RetryableError -> {
                    eventQueue.enqueue(payloadJson)
                    configStore.setLastStatus("Queued offline (${eventQueue.size()}): ${res.detail}")
                    EventQueueWorker.enqueueFlush(applicationContext)
                }
                is SendResult.AuthError -> {
                    eventQueue.enqueue(payloadJson)
                    configStore.setLastStatus("Auth error (${res.detail}); queued (${eventQueue.size()})")
                }
                is SendResult.BadPayload -> {
                    configStore.setLastStatus("Rejected payload (${res.detail})")
                }
            }
        }
    }

    private fun isDuplicateWithinWindow(fingerprint: String): Boolean {
        val now = SystemClock.elapsedRealtime()
        // Periodically prune stale fingerprints to keep memory bounded.
        if (recentFingerprints.size > 128) {
            val cutoff = now - DEDUP_WINDOW_MS
            recentFingerprints.entries.removeIf { it.value < cutoff }
        }
        val prev = recentFingerprints.put(fingerprint, now)
        return prev != null && (now - prev) < DEDUP_WINDOW_MS
    }

    private fun resolveAppLabel(pkgName: String): String {
        return try {
            val info = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                packageManager.getApplicationInfo(pkgName, PackageManager.ApplicationInfoFlags.of(0))
            } else {
                @Suppress("DEPRECATION")
                packageManager.getApplicationInfo(pkgName, 0)
            }
            packageManager.getApplicationLabel(info).toString()
        } catch (_: Exception) {
            pkgName
        }
    }

    override fun onDestroy() {
        serviceScope.cancel()
        super.onDestroy()
    }

    companion object {
        const val DEDUP_WINDOW_MS = 3_000L
    }
}
