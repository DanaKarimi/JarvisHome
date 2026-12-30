package com.jarvis.tabletbridge.receiver

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.jarvis.tabletbridge.storage.PendingEventQueue
import com.jarvis.tabletbridge.worker.EventQueueWorker

/**
 * Re-schedules queued event retries after a wall-tablet reboot.
 */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        if (intent?.action != Intent.ACTION_BOOT_COMPLETED) return
        val queue = PendingEventQueue(context)
        if (queue.size() > 0) {
            EventQueueWorker.enqueueFlush(context)
        }
    }
}
