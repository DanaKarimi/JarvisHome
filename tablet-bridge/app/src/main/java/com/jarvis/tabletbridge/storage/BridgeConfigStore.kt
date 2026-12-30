package com.jarvis.tabletbridge.storage

import android.content.Context
import android.content.SharedPreferences
import android.util.Log
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

/**
 * Runtime configuration store for the tablet bridge.
 *
 * Security notes:
 * - The device token (`X-Device-Token`) is stored in Keystore-backed `EncryptedSharedPreferences`.
 * - If an OEM tablet ROM fails Keystore initialization, the store falls back to app-private
 *   `MODE_PRIVATE` SharedPreferences and exposes `isEncryptedStorage = false` so the UI
 *   warns the operator transparently.
 * - `package_allowlist` defaults to EMPTY (`emptySet()`) so nothing is read or forwarded
 *   until the user explicitly opts in to smart-home app packages.
 */
class BridgeConfigStore(context: Context) {

    private val appContext = context.applicationContext
    private val prefs: SharedPreferences
    val isEncryptedStorage: Boolean

    init {
        var createdEncrypted: SharedPreferences? = null
        var encrypted = false
        try {
            val masterKey = MasterKey.Builder(appContext)
                .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
                .build()
            createdEncrypted = EncryptedSharedPreferences.create(
                appContext,
                ENCRYPTED_PREFS_NAME,
                masterKey,
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
            )
            encrypted = true
        } catch (exc: Exception) {
            // Fallback strictly for tablets with broken/unavailable Android Keystore providers.
            Log.w(TAG, "EncryptedSharedPreferences unavailable; falling back to MODE_PRIVATE prefs", exc)
        }
        prefs = createdEncrypted ?: appContext.getSharedPreferences(FALLBACK_PREFS_NAME, Context.MODE_PRIVATE)
        isEncryptedStorage = encrypted
    }

    fun getServerBaseUrl(): String =
        prefs.getString(KEY_SERVER_URL, "")?.trim()?.trimEnd('/') ?: ""

    fun getDeviceToken(): String =
        prefs.getString(KEY_DEVICE_TOKEN, "")?.trim() ?: ""

    fun getPackageAllowlistRaw(): String =
        prefs.getString(KEY_ALLOWLIST_RAW, "") ?: ""

    fun getPackageAllowlist(): Set<String> =
        parseAllowlistCsv(getPackageAllowlistRaw())

    fun saveConfig(serverBaseUrl: String, deviceToken: String, allowlistCsv: String) {
        val cleanUrl = serverBaseUrl.trim().trimEnd('/')
        val cleanToken = deviceToken.trim()
        val cleanAllowlist = parseAllowlistCsv(allowlistCsv).sorted().joinToString(", ")
        prefs.edit()
            .putString(KEY_SERVER_URL, cleanUrl)
            .putString(KEY_DEVICE_TOKEN, cleanToken)
            .putString(KEY_ALLOWLIST_RAW, cleanAllowlist)
            .apply()
    }

    fun getLastStatus(): String =
        prefs.getString(KEY_LAST_STATUS, "Idle (not yet tested)") ?: "Idle"

    fun setLastStatus(status: String) {
        prefs.edit().putString(KEY_LAST_STATUS, status).apply()
    }

    companion object {
        private const val TAG = "JarvisBridgeConfig"
        private const val ENCRYPTED_PREFS_NAME = "jarvis_bridge_secure_prefs"
        private const val FALLBACK_PREFS_NAME = "jarvis_bridge_fallback_prefs"

        private const val KEY_SERVER_URL = "server_base_url"
        private const val KEY_DEVICE_TOKEN = "device_token"
        private const val KEY_ALLOWLIST_RAW = "package_allowlist_raw"
        private const val KEY_LAST_STATUS = "last_status"

        /**
         * Opt-in smart-home example presets ONLY — never enabled by default.
         * Users explicitly click the preset button or type their exact package names.
         */
        val EXAMPLE_SMART_HOME_PACKAGES: List<String> = listOf(
            "com.tuya.smartlife",
            "com.tuya.smart",
            "com.quixhome.app",
        )

        fun parseAllowlistCsv(raw: String): Set<String> =
            raw.split(',', ';', '\n')
                .map { it.trim().lowercase() }
                .filter { it.isNotEmpty() && it.contains('.') }
                .toSet()
    }
}
