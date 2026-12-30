package com.jarvis.tabletbridge.network

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit

sealed class SendResult {
    data class Success(val code: Int) : SendResult()
    data class AuthError(val code: Int, val detail: String) : SendResult()
    data class RetryableError(val detail: String) : SendResult()
    data class BadPayload(val code: Int, val detail: String) : SendResult()
}

/**
 * Lightweight OkHttp client with short timeouts posting household notifications
 * to Jarvis `POST /api/ingest/notification` using the `X-Device-Token` header.
 */
class NotificationApiClient(
    private val httpClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(8, TimeUnit.SECONDS)
        .writeTimeout(8, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build(),
) {

    fun send(serverBaseUrl: String, deviceToken: String, payloadJson: String): SendResult {
        val cleanBase = serverBaseUrl.trim().trimEnd('/')
        val cleanToken = deviceToken.trim()
        if (cleanBase.isEmpty() || cleanToken.isEmpty()) {
            return SendResult.AuthError(0, "Server URL or X-Device-Token is not configured")
        }

        val endpoint = "$cleanBase$INGEST_PATH"
        val request = Request.Builder()
            .url(endpoint)
            .addHeader(HEADER_DEVICE_TOKEN, cleanToken)
            .addHeader("Content-Type", "application/json")
            .post(payloadJson.toRequestBody(JSON_MEDIA_TYPE))
            .build()

        return try {
            httpClient.newCall(request).execute().use { response ->
                val code = response.code
                when {
                    code in 200..299 -> SendResult.Success(code)
                    code == 401 || code == 403 -> SendResult.AuthError(code, "Unauthorized ($code)")
                    code == 429 || code in 500..599 -> SendResult.RetryableError("HTTP $code")
                    else -> SendResult.BadPayload(code, "HTTP $code")
                }
            }
        } catch (exc: IOException) {
            SendResult.RetryableError(exc.message ?: "Network unreachable")
        }
    }

    companion object {
        const val INGEST_PATH = "/api/ingest/notification"
        const val HEADER_DEVICE_TOKEN = "X-Device-Token"
        private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()
    }
}
