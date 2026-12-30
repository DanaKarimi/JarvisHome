package com.jarvis.tabletbridge.ui

import android.content.ComponentName
import android.content.Intent
import android.os.Bundle
import android.provider.Settings
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import com.jarvis.tabletbridge.R
import com.jarvis.tabletbridge.storage.BridgeConfigStore
import com.jarvis.tabletbridge.storage.NotificationPayload
import com.jarvis.tabletbridge.storage.PendingEventQueue
import com.jarvis.tabletbridge.network.NotificationApiClient
import com.jarvis.tabletbridge.network.SendResult
import com.jarvis.tabletbridge.service.JarvisNotificationListenerService
import com.jarvis.tabletbridge.worker.EventQueueWorker
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.Instant

/**
 * Minimal configuration & diagnostic screen for the wall-mounted Android tablet bridge.
 */
class MainActivity : AppCompatActivity() {

    private val uiScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val apiClient = NotificationApiClient()

    private lateinit var configStore: BridgeConfigStore
    private lateinit var eventQueue: PendingEventQueue

    private lateinit var statusSummaryText: TextView
    private lateinit var storageModeText: TextView
    private lateinit var serverUrlInput: EditText
    private lateinit var deviceTokenInput: EditText
    private lateinit var allowlistInput: EditText

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)

        configStore = BridgeConfigStore(applicationContext)
        eventQueue = PendingEventQueue(applicationContext)

        statusSummaryText = findViewById(R.id.statusSummaryText)
        storageModeText = findViewById(R.id.storageModeText)
        serverUrlInput = findViewById(R.id.serverUrlInput)
        deviceTokenInput = findViewById(R.id.deviceTokenInput)
        allowlistInput = findViewById(R.id.allowlistInput)

        serverUrlInput.setText(configStore.getServerBaseUrl())
        deviceTokenInput.setText(configStore.getDeviceToken())
        allowlistInput.setText(configStore.getPackageAllowlistRaw())

        storageModeText.text = if (configStore.isEncryptedStorage) {
            "Token storage: Android Keystore (EncryptedSharedPreferences)"
        } else {
            "Warning: Keystore unavailable — using app-private MODE_PRIVATE fallback"
        }

        findViewById<Button>(R.id.presetSmartHomeButton).setOnClickListener {
            allowlistInput.setText(BridgeConfigStore.EXAMPLE_SMART_HOME_PACKAGES.joinToString(", "))
            Toast.makeText(this, "Filled example smart-home packages. Review and click Save.", Toast.LENGTH_SHORT).show()
        }

        findViewById<Button>(R.id.saveConfigButton).setOnClickListener {
            saveCurrentFields()
            Toast.makeText(this, "Configuration saved", Toast.LENGTH_SHORT).show()
            refreshStatusCard()
        }

        findViewById<Button>(R.id.testEventButton).setOnClickListener {
            saveCurrentFields()
            sendTestLockEvent()
        }

        findViewById<Button>(R.id.flushQueueButton).setOnClickListener {
            EventQueueWorker.enqueueFlush(applicationContext)
            Toast.makeText(this, "Scheduled queue flush", Toast.LENGTH_SHORT).show()
            refreshStatusCard()
        }

        findViewById<Button>(R.id.notificationAccessButton).setOnClickListener {
            startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
        }

        findViewById<Button>(R.id.batterySettingsButton).setOnClickListener {
            try {
                startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            } catch (_: Exception) {
                startActivity(Intent(Settings.ACTION_SETTINGS))
            }
        }
    }

    override fun onResume() {
        super.onResume()
        refreshStatusCard()
    }

    private fun saveCurrentFields() {
        configStore.saveConfig(
            serverBaseUrl = serverUrlInput.text.toString(),
            deviceToken = deviceTokenInput.text.toString(),
            allowlistCsv = allowlistInput.text.toString(),
        )
    }

    private fun sendTestLockEvent() {
        val serverUrl = configStore.getServerBaseUrl()
        val token = configStore.getDeviceToken()
        val payload = NotificationPayload(
            packageName = "com.jarvis.tabletbridge.test",
            appName = "Jarvis Test Lock",
            title = "Test Door Lock Event",
            body = "Tablet bridge connectivity check succeeded",
            timestamp = Instant.now().toString(),
            extras = mapOf("synthetic" to true),
        ).toJsonString()

        statusSummaryText.text = "Sending test lock event..."
        uiScope.launch {
            val result = withContext(Dispatchers.IO) {
                apiClient.send(serverUrl, token, payload)
            }
            when (result) {
                is SendResult.Success -> {
                    configStore.setLastStatus("Test OK (HTTP ${result.code})")
                    Toast.makeText(this@MainActivity, "Test lock event delivered!", Toast.LENGTH_SHORT).show()
                }
                is SendResult.AuthError -> {
                    configStore.setLastStatus("Test Auth Failed: ${result.detail}")
                    Toast.makeText(this@MainActivity, "Auth error: check X-Device-Token", Toast.LENGTH_LONG).show()
                }
                is SendResult.RetryableError -> {
                    eventQueue.enqueue(payload)
                    EventQueueWorker.enqueueFlush(applicationContext)
                    configStore.setLastStatus("Offline — queued test event (${result.detail})")
                    Toast.makeText(this@MainActivity, "Queued for retry when online", Toast.LENGTH_LONG).show()
                }
                is SendResult.BadPayload -> {
                    configStore.setLastStatus("Test rejected: ${result.detail}")
                }
            }
            refreshStatusCard()
        }
    }

    private fun refreshStatusCard() {
        val listenerEnabled = isNotificationListenerEnabled()
        val allowlistCount = configStore.getPackageAllowlist().size
        val queuedCount = eventQueue.size()
        statusSummaryText.text = buildString {
            appendLine("Notification Access: ${if (listenerEnabled) "ENABLED" else "DISABLED"}")
            appendLine("Allowed Packages: $allowlistCount")
            appendLine("Queued Offline Events: $queuedCount")
            append("Last Status: ${configStore.getLastStatus()}")
        }
    }

    private fun isNotificationListenerEnabled(): Boolean {
        val flat = Settings.Secure.getString(contentResolver, "enabled_notification_listeners").orEmpty()
        val expected = ComponentName(this, JarvisNotificationListenerService::class.java).flattenToString()
        return flat.split(':').any { it.equals(expected, ignoreCase = true) }
    }

    override fun onDestroy() {
        uiScope.cancel()
        super.onDestroy()
    }
}
