package com.jarvis.tabletbridge.worker

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.jarvis.tabletbridge.storage.BridgeConfigStore
import com.jarvis.tabletbridge.storage.PendingEventQueue
import com.jarvis.tabletbridge.network.NotificationApiClient
import com.jarvis.tabletbridge.network.SendResult
import java.util.concurrent.TimeUnit

/**
 * WorkManager background worker draining `PendingEventQueue` once connectivity returns.
 */
class EventQueueWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        val config = BridgeConfigStore(applicationContext)
        val queue = PendingEventQueue(applicationContext)
        val client = NotificationApiClient()

        val serverUrl = config.getServerBaseUrl()
        val token = config.getDeviceToken()
        val pending = queue.peekAll()
        if (pending.isEmpty()) {
            return Result.success()
        }
        if (serverUrl.isEmpty() || token.isEmpty()) {
            config.setLastStatus("Queue paused (${pending.size} pending): configure Server URL and token")
            return Result.failure()
        }

        val remaining = mutableListOf<String>()
        var sentCount = 0
        var shouldRetry = false

        for (index in pending.indices) {
            val payload = pending[index]
            if (shouldRetry) {
                remaining.add(payload)
                continue
            }
            when (val res = client.send(serverUrl, token, payload)) {
                is SendResult.Success -> sentCount += 1
                is SendResult.BadPayload -> {
                    // Drop malformed payload to avoid blocking the FIFO queue forever.
                }
                is SendResult.AuthError -> {
                    remaining.addAll(pending.subList(index, pending.size))
                    queue.replaceAll(remaining)
                    config.setLastStatus("Auth error (${res.detail}); ${remaining.size} event(s) retained")
                    return Result.failure()
                }
                is SendResult.RetryableError -> {
                    shouldRetry = true
                    remaining.add(payload)
                }
            }
        }

        queue.replaceAll(remaining)
        return if (shouldRetry) {
            config.setLastStatus("Retrying later: sent $sentCount, ${remaining.size} queued")
            Result.retry()
        } else {
            config.setLastStatus("Queue flushed: sent $sentCount event(s)")
            Result.success()
        }
    }

    companion object {
        private const val UNIQUE_WORK_NAME = "jarvis_event_queue_flush"

        fun enqueueFlush(context: Context) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()

            val request = OneTimeWorkRequestBuilder<EventQueueWorker>()
                .setConstraints(constraints)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS)
                .build()

            WorkManager.getInstance(context.applicationContext)
                .enqueueUniqueWork(UNIQUE_WORK_NAME, ExistingWorkPolicy.KEEP, request)
        }
    }
}
