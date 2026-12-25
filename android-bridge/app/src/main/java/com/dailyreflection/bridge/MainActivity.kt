package com.dailyreflection.bridge

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.ComponentActivity
import androidx.browser.customtabs.CustomTabColorSchemeParams
import androidx.browser.customtabs.CustomTabsIntent
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.HeartRateVariabilityRmssdRecord
import androidx.health.connect.client.records.OxygenSaturationRecord
import androidx.health.connect.client.records.RespiratoryRateRecord
import androidx.health.connect.client.records.RestingHeartRateRecord
import androidx.health.connect.client.records.SkinTemperatureRecord
import androidx.health.connect.client.records.SleepSessionRecord
import androidx.health.connect.client.records.StepsRecord
import androidx.health.connect.client.request.AggregateRequest
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.time.TimeRangeFilter
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

class MainActivity : ComponentActivity() {

    private val prefs by lazy {
        getSharedPreferences("daily_reflection_bridge", Context.MODE_PRIVATE)
    }

    private val corePermissions = setOf(
        HealthPermission.getReadPermission(SleepSessionRecord::class),
        HealthPermission.getReadPermission(HeartRateVariabilityRmssdRecord::class),
    )

    private val permissions = corePermissions + setOf(
        HealthPermission.getReadPermission(RestingHeartRateRecord::class),
        HealthPermission.getReadPermission(SkinTemperatureRecord::class),
        HealthPermission.getReadPermission(RespiratoryRateRecord::class),
        HealthPermission.getReadPermission(OxygenSaturationRecord::class),
        HealthPermission.getReadPermission(StepsRecord::class),
    )

    private val awakeStages = setOf(
        SleepSessionRecord.STAGE_TYPE_AWAKE,
        SleepSessionRecord.STAGE_TYPE_AWAKE_IN_BED,
        SleepSessionRecord.STAGE_TYPE_OUT_OF_BED,
    )

    private lateinit var statusText: TextView
    private lateinit var urlInput: EditText
    private lateinit var secretInput: EditText
    private var autoLaunched = false

    private val requestPermissions = registerForActivityResult(
        PermissionController.createRequestPermissionResultContract()
    ) { granted ->
        if (granted.isNotEmpty()) {
            statusText.text = "Health Connect access granted (${granted.size}/${permissions.size}). Opening Daily Reflection."
            if (getBridgeSecret().isNotBlank()) {
                readAndOpenReflection()
            }
        } else {
            statusText.text = "Health Connect permissions were not granted."
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        buildUi()

        if (!autoLaunched && getBridgeSecret().isNotBlank()) {
            autoLaunched = true
            lifecycleScope.launch {
                val client = getHealthConnectClient() ?: return@launch
                val granted = client.permissionController.getGrantedPermissions()
                if (granted.containsAll(corePermissions)) {
                    readAndOpenReflection()
                } else {
                    statusText.text = "Tap 'Grant Health Connect Access' once to finish setup."
                }
            }
        }
    }

    private fun buildUi() {
        val olive = Color.parseColor("#577023")
        val sageBg = Color.parseColor("#EEF1E9")
        val darkText = Color.parseColor("#202124")
        val mutedText = Color.parseColor("#5F6368")

        val scroll = ScrollView(this).apply {
            setBackgroundColor(sageBg)
        }

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val pad = dp(20)
            setPadding(pad, dp(40), pad, pad)
        }

        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            setPadding(dp(20), dp(20), dp(20), dp(20))
        }

        val accentBar = TextView(this).apply {
            setBackgroundColor(olive)
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                dp(8),
            ).apply { bottomMargin = dp(16) }
        }
        card.addView(accentBar)

        card.addView(TextView(this).apply {
            text = "Daily Reflection Bridge"
            textSize = 24f
            setTextColor(darkText)
            setTypeface(typeface, Typeface.NORMAL)
        })

        statusText = TextView(this).apply {
            text = if (getBridgeSecret().isBlank()) {
                "Enter your BRIDGE_API_KEY from Vercel and save, then grant Health Connect access once."
            } else {
                "Tap below to read Sleep & HRV and open your Daily Reflection form."
            }
            textSize = 14f
            setTextColor(mutedText)
            setPadding(0, dp(8), 0, dp(16))
        }
        card.addView(statusText)

        card.addView(Button(this).apply {
            text = "Open Daily Reflection"
            setBackgroundColor(olive)
            setTextColor(Color.WHITE)
            setOnClickListener { onOpenClicked() }
        })

        card.addView(Button(this).apply {
            text = "Grant Health Connect Access"
            setBackgroundColor(Color.TRANSPARENT)
            setTextColor(olive)
            setOnClickListener { requestPermissions.launch(permissions) }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = dp(8) }
        })

        val settingsHeader = TextView(this).apply {
            text = "Settings"
            textSize = 16f
            setTextColor(darkText)
            setTypeface(typeface, Typeface.BOLD)
            setPadding(0, dp(24), 0, dp(8))
        }
        card.addView(settingsHeader)

        card.addView(TextView(this).apply {
            text = "Web App URL"
            textSize = 13f
            setTextColor(mutedText)
        })
        urlInput = EditText(this).apply {
            setText(getBaseUrl())
            inputType = InputType.TYPE_TEXT_VARIATION_URI
            hint = DEFAULT_BASE_URL
        }
        card.addView(urlInput)

        card.addView(TextView(this).apply {
            text = "Bridge Secret (BRIDGE_API_KEY)"
            textSize = 13f
            setTextColor(mutedText)
            setPadding(0, dp(12), 0, 0)
        })
        secretInput = EditText(this).apply {
            setText(getBridgeSecret())
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            hint = "Paste BRIDGE_API_KEY"
        }
        card.addView(secretInput)

        card.addView(Button(this).apply {
            text = "Save Settings"
            setBackgroundColor(olive)
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = dp(16) }
            setOnClickListener {
                val cleanUrl = urlInput.text.toString().trim().trimEnd('/')
                val cleanSecret = secretInput.text.toString().trim()
                prefs.edit()
                    .putString(KEY_BASE_URL, cleanUrl.ifBlank { DEFAULT_BASE_URL })
                    .putString(KEY_BRIDGE_SECRET, cleanSecret)
                    .apply()
                statusText.text = "Settings saved."
            }
        })

        root.addView(card)
        scroll.addView(root)
        setContentView(scroll)
    }

    private fun onOpenClicked() {
        if (getBridgeSecret().isBlank()) {
            statusText.text = "Please save your BRIDGE_API_KEY first."
            return
        }
        lifecycleScope.launch {
            val client = getHealthConnectClient() ?: return@launch
            val granted = client.permissionController.getGrantedPermissions()
            if (granted.none { it in permissions }) {
                requestPermissions.launch(permissions)
                return@launch
            }
            readAndOpenReflection()
        }
    }

    private fun getHealthConnectClient(): HealthConnectClient? {
        val status = HealthConnectClient.getSdkStatus(this)
        if (status != HealthConnectClient.SDK_AVAILABLE) {
            statusText.text = "Health Connect is not available on this device (status $status)."
            return null
        }
        return HealthConnectClient.getOrCreate(this)
    }

    private fun readAndOpenReflection() {
        lifecycleScope.launch {
            val client = getHealthConnectClient() ?: return@launch
            val secret = getBridgeSecret()
            if (secret.isBlank()) {
                statusText.text = "Please save your BRIDGE_API_KEY first."
                return@launch
            }

            statusText.text = "Reading Sleep & HRV from Health Connect..."
            val zone = ZoneId.systemDefault()
            val today = LocalDate.now(zone)
            val queryStart = today.minusDays(1).atTime(12, 0).atZone(zone).toInstant()
            val queryEnd = today.plusDays(1).atStartOfDay(zone).toInstant()
            val hhmmFormatter = DateTimeFormatter.ofPattern("HH:mm", Locale.US)

            var bedtime = ""
            var wakeTime = ""
            var hoursSlept = ""
            var hrvMs = ""
            var hrvStart = today.minusDays(1).atTime(18, 0).atZone(zone).toInstant()
            var hrvEnd = queryEnd
            val extraObj = JSONObject()

            try {
                val sleepResponse = client.readRecords(
                    ReadRecordsRequest(
                        recordType = SleepSessionRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(queryStart, queryEnd),
                    )
                )
                val todaySessions = sleepResponse.records.filter {
                    it.endTime.atZone(zone).toLocalDate() == today
                }
                val mainSleep = todaySessions.maxByOrNull {
                    Duration.between(it.startTime, it.endTime).toMinutes()
                }
                if (mainSleep != null) {
                    bedtime = mainSleep.startTime.atZone(zone).format(hhmmFormatter)
                    wakeTime = mainSleep.endTime.atZone(zone).format(hhmmFormatter)
                    val totalSeconds = Duration.between(mainSleep.startTime, mainSleep.endTime).seconds
                    val asleepSeconds = if (mainSleep.stages.isNotEmpty()) {
                        mainSleep.stages
                            .filter { it.stage !in awakeStages }
                            .sumOf { Duration.between(it.startTime, it.endTime).seconds }
                    } else {
                        totalSeconds
                    }
                    hoursSlept = String.format(Locale.US, "%.2f", (asleepSeconds / 60.0) / 60.0)
                    if (totalSeconds > 0) {
                        val eff = (asleepSeconds.toDouble() / totalSeconds.toDouble()) * 100.0
                        extraObj.put("sleep_efficiency_pct", String.format(Locale.US, "%.1f", eff))
                    }
                    if (mainSleep.stages.isNotEmpty()) {
                        val deepSec = mainSleep.stages
                            .filter { it.stage == SleepSessionRecord.STAGE_TYPE_DEEP }
                            .sumOf { Duration.between(it.startTime, it.endTime).seconds }
                        val remSec = mainSleep.stages
                            .filter { it.stage == SleepSessionRecord.STAGE_TYPE_REM }
                            .sumOf { Duration.between(it.startTime, it.endTime).seconds }
                        val awakeSec = mainSleep.stages
                            .filter { it.stage in awakeStages }
                            .sumOf { Duration.between(it.startTime, it.endTime).seconds }
                        if (deepSec > 0) extraObj.put("sleep_deep_min", Math.round(deepSec / 60.0).toString())
                        if (remSec > 0) extraObj.put("sleep_rem_min", Math.round(remSec / 60.0).toString())
                        if (awakeSec > 0) extraObj.put("sleep_awake_min", Math.round(awakeSec / 60.0).toString())
                    }
                    hrvStart = mainSleep.startTime
                    hrvEnd = mainSleep.endTime
                }
            } catch (exc: Exception) {
                statusText.text = "Could not read Sleep: ${exc.message}"
            }

            try {
                val hrvResponse = client.readRecords(
                    ReadRecordsRequest(
                        recordType = HeartRateVariabilityRmssdRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(hrvStart, hrvEnd),
                    )
                )
                val values = hrvResponse.records
                    .map { it.heartRateVariabilityMillis }
                    .filter { it > 0.0 }
                    .sorted()
                if (values.isNotEmpty()) {
                    val mid = values.size / 2
                    val median = if (values.size % 2 == 1) {
                        values[mid]
                    } else {
                        (values[mid - 1] + values[mid]) / 2.0
                    }
                    hrvMs = String.format(Locale.US, "%.1f", median)
                }
            } catch (exc: Exception) {
                statusText.text = "Could not read HRV: ${exc.message}"
            }

            val dayStart = today.atStartOfDay(zone).toInstant()
            val nowInstant = Instant.now()

            try {
                val rhrResponse = client.readRecords(
                    ReadRecordsRequest(
                        recordType = RestingHeartRateRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(dayStart, nowInstant),
                    )
                )
                val latestRhr = rhrResponse.records.maxByOrNull { it.time }
                if (latestRhr != null) {
                    extraObj.put("resting_hr_bpm", latestRhr.beatsPerMinute.toString())
                }
            } catch (_: Exception) {
            }

            try {
                val tempResponse = client.readRecords(
                    ReadRecordsRequest(
                        recordType = SkinTemperatureRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(hrvStart, hrvEnd),
                    )
                )
                val deltas = tempResponse.records.flatMap { it.deltas }.map { it.delta.inCelsius }
                if (deltas.isNotEmpty()) {
                    val meanDelta = deltas.average()
                    extraObj.put("skin_temp_delta_c", String.format(Locale.US, "%.2f", meanDelta))
                }
            } catch (_: Exception) {
            }

            try {
                val respResponse = client.readRecords(
                    ReadRecordsRequest(
                        recordType = RespiratoryRateRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(hrvStart, hrvEnd),
                    )
                )
                val rates = respResponse.records.map { it.rate }.filter { it > 0.0 }
                if (rates.isNotEmpty()) {
                    extraObj.put("respiratory_rate", String.format(Locale.US, "%.1f", rates.average()))
                }
            } catch (_: Exception) {
            }

            try {
                val spo2Response = client.readRecords(
                    ReadRecordsRequest(
                        recordType = OxygenSaturationRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(hrvStart, hrvEnd),
                    )
                )
                val pcts = spo2Response.records.map { it.percentage.value }.filter { it > 0.0 }
                if (pcts.isNotEmpty()) {
                    extraObj.put("spo2_pct", String.format(Locale.US, "%.1f", pcts.average()))
                }
            } catch (_: Exception) {
            }

            try {
                val agg = client.aggregate(
                    AggregateRequest(
                        metrics = setOf(StepsRecord.COUNT_TOTAL),
                        timeRangeFilter = TimeRangeFilter.between(dayStart, nowInstant),
                    )
                )
                val stepCount = agg[StepsRecord.COUNT_TOTAL]
                if (stepCount != null && stepCount >= 0L) {
                    extraObj.put("steps", stepCount.toString())
                }
            } catch (_: Exception) {
            }

            val dateStr = today.toString()
            val ts = (System.currentTimeMillis() / 1000L).toString()
            val extraJson = if (extraObj.length() > 0) extraObj.toString() else ""
            val canonical = if (extraJson.isNotEmpty()) {
                "$ts|$dateStr|$bedtime|$wakeTime|$hoursSlept|$hrvMs|$extraJson"
            } else {
                "$ts|$dateStr|$bedtime|$wakeTime|$hoursSlept|$hrvMs"
            }
            val sig = hmacSha256Hex(secret, canonical)

            val uriBuilder = Uri.parse("${getBaseUrl()}/bridge").buildUpon()
                .appendQueryParameter("ts", ts)
                .appendQueryParameter("date", dateStr)
                .appendQueryParameter("bedtime", bedtime)
                .appendQueryParameter("wake_time", wakeTime)
                .appendQueryParameter("hours_slept", hoursSlept)
                .appendQueryParameter("hrv_ms", hrvMs)
            if (extraJson.isNotEmpty()) {
                uriBuilder.appendQueryParameter("extra", extraJson)
            }
            val uri = uriBuilder.appendQueryParameter("sig", sig).build()

            statusText.text = "Opening Daily Reflection..."
            val colorScheme = CustomTabColorSchemeParams.Builder()
                .setToolbarColor(Color.parseColor("#577023"))
                .build()
            val customTabsIntent = CustomTabsIntent.Builder()
                .setDefaultColorSchemeParams(colorScheme)
                .build()
            customTabsIntent.launchUrl(this@MainActivity, uri)
        }
    }

    private fun hmacSha256Hex(secret: String, data: String): String {
        val mac = Mac.getInstance("HmacSHA256")
        val keySpec = SecretKeySpec(secret.toByteArray(Charsets.UTF_8), "HmacSHA256")
        mac.init(keySpec)
        val raw = mac.doFinal(data.toByteArray(Charsets.UTF_8))
        return raw.joinToString("") { "%02x".format(it) }
    }

    private fun getBaseUrl(): String =
        prefs.getString(KEY_BASE_URL, DEFAULT_BASE_URL) ?: DEFAULT_BASE_URL

    private fun getBridgeSecret(): String =
        prefs.getString(KEY_BRIDGE_SECRET, "") ?: ""

    private fun dp(value: Int): Int =
        (value * resources.displayMetrics.density).toInt()

    companion object {
        private const val DEFAULT_BASE_URL = "https://health-adaptor.vercel.app"
        private const val KEY_BASE_URL = "base_url"
        private const val KEY_BRIDGE_SECRET = "bridge_secret"
    }
}
