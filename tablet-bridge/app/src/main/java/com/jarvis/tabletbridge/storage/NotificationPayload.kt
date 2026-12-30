package com.jarvis.tabletbridge.storage

import org.json.JSONObject

/**
 * Payload schema matching Jarvis FastAPI `POST /api/ingest/notification`.
 */
data class NotificationPayload(
    val packageName: String,
    val appName: String,
    val title: String,
    val body: String,
    val timestamp: String,
    val extras: Map<String, Any?> = emptyMap(),
) {
    fun toJsonObject(): JSONObject {
        val extrasJson = JSONObject()
        for ((key, value) in extras) {
            if (value != null) {
                extrasJson.put(key, value)
            }
        }
        return JSONObject().apply {
            put("package_name", packageName)
            put("app_name", appName)
            put("title", title)
            put("body", body)
            put("timestamp", timestamp)
            put("extras", extrasJson)
        }
    }

    fun toJsonString(): String = toJsonObject().toString()
}
