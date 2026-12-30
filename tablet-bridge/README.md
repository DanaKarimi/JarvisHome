# Jarvis Android Tablet Bridge (`tablet-bridge/`)

Lightweight Kotlin Android companion service that forwards **opt-in** smart-home notifications (e.g., door lock or Tuya/QuixHome alerts) from a wall-mounted Android tablet to Jarvis's `POST /api/ingest/notification` endpoint.

## Privacy & Security Guarantees

- **Empty Default Allowlist:** `BridgeConfigStore` ships with `emptySet()`. Nothing is read or transmitted until you explicitly enter smart-home package IDs (or tap **Fill Example Smart-Home Presets** and click **Save**).
- **Zero Messaging / Banking Access:** Notification extras are only inspected after verifying `sbn.packageName` is in your allowlist. Messaging, SMS, email, and banking apps are never read or forwarded.
- **3-Second Deduplication:** `JarvisNotificationListenerService` drops duplicate `(package_name, title, body)` alerts posted within `3000 ms`.
- **Token Security:** `X-Device-Token` is stored in Android Keystore-backed `EncryptedSharedPreferences` (`AES256_SIV`/`AES256_GCM`). On OEM tablet ROMs where Keystore initialization fails, it falls back transparently to app-private `MODE_PRIVATE` storage and displays a warning banner in the UI.
- **No Backups & Offline Queue:** `android:allowBackup="false"`. Failed uploads (`IOException`, `429`, `5xx`) persist in a FIFO disk queue (`pending_events.json`, capped at 200 items) and flush automatically via `EventQueueWorker` (`WorkManager`) once connectivity returns (including after tablet reboot via `BootReceiver`).

## Ingestion API Contract

Posts JSON to `<SERVER_BASE_URL>/api/ingest/notification` with header `X-Device-Token: <TABLET_BRIDGE_TOKEN>`:

```json
{
  "package_name": "com.tuya.smartlife",
  "app_name": "Smart Life",
  "title": "Front Door Lock",
  "body": "Door locked",
  "timestamp": "2026-12-30T00:00:00Z",
  "extras": {}
}
```

## Build APK (One Command or Android Studio)

1. **Android Studio (Recommended):**
   - Open `tablet-bridge/` in Android Studio (JDK 17, Android SDK 35).
   - Let Gradle sync, then choose **Build -> Build Bundle(s) / APK(s) -> Build APK(s)**.
   - Install to your tablet:
     ```bash
     adb install -r app/build/outputs/apk/debug/app-debug.apk
     ```

2. **CLI Build (requires JDK 17 + Android SDK + Gradle 8.9):**
   ```bash
   cd tablet-bridge
   gradle assembleDebug
   adb install -r app/build/outputs/apk/debug/app-debug.apk
   ```

> **Note:** Build outputs (`*.apk`, `*.jks`, `*.keystore`, `.gradle/`, `build/`, `app/build/`, `local.properties`) are strictly ignored in `.gitignore`.

## Tablet Setup Checklist

1. Open **Jarvis Tablet Bridge**, enter your Jarvis server base URL (e.g., `https://jarvis.example.com` or your local LAN URL) and `TABLET_BRIDGE_TOKEN`.
2. Add your smart-home app package IDs (or tap **Fill Example Smart-Home Presets** and review), then tap **Save Configuration**.
3. Tap **Open Notification Access Settings** and enable **Jarvis Household Event Bridge**.
4. Tap **Battery / Doze Exemption Guidance** and set **Jarvis Tablet Bridge** to **Unrestricted / Don't Optimize** so Android keeps the listener active 24/7.
5. Tap **Send Test Lock Event** and verify the event appears live in Jarvis Home Radar's **Live Feed**.
