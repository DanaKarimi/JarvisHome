package com.jarvis.tabletbridge.storage

import android.content.Context
import org.json.JSONArray
import java.io.File

/**
 * Compact, synchronized, disk-backed FIFO queue for failed notification uploads.
 * Capped at `MAX_QUEUE_SIZE` entries so an offline tablet never bloats storage.
 */
class PendingEventQueue(context: Context) {

    private val queueFile = File(context.applicationContext.filesDir, QUEUE_FILENAME)

    fun enqueue(payloadJson: String) {
        synchronized(LOCK) {
            val items = readAllUnlocked().toMutableList()
            items.add(payloadJson)
            while (items.size > MAX_QUEUE_SIZE) {
                items.removeAt(0)
            }
            writeAllUnlocked(items)
        }
    }

    fun peekAll(): List<String> {
        synchronized(LOCK) {
            return readAllUnlocked()
        }
    }

    fun replaceAll(remaining: List<String>) {
        synchronized(LOCK) {
            val capped = if (remaining.size > MAX_QUEUE_SIZE) {
                remaining.takeLast(MAX_QUEUE_SIZE)
            } else {
                remaining
            }
            writeAllUnlocked(capped)
        }
    }

    fun size(): Int {
        synchronized(LOCK) {
            return readAllUnlocked().size
        }
    }

    private fun readAllUnlocked(): List<String> {
        if (!queueFile.exists()) return emptyList()
        return try {
            val raw = queueFile.readText(Charsets.UTF_8)
            val arr = JSONArray(raw)
            buildList {
                for (i in 0 until arr.length()) {
                    val item = arr.optString(i, "")
                    if (item.isNotBlank()) add(item)
                }
            }
        } catch (_: Exception) {
            emptyList()
        }
    }

    private fun writeAllUnlocked(items: List<String>) {
        val arr = JSONArray()
        for (item in items) {
            arr.put(item)
        }
        queueFile.parentFile?.mkdirs()
        queueFile.writeText(arr.toString(), Charsets.UTF_8)
    }

    companion object {
        private val LOCK = Any()
        private const val QUEUE_FILENAME = "pending_events.json"
        const val MAX_QUEUE_SIZE = 200
    }
}
