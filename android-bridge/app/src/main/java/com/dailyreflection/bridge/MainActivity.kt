package com.dailyreflection.bridge

import android.content.ComponentName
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
import androidx.browser.customtabs.CustomTabsClient
import androidx.browser.customtabs.CustomTabsIntent
import androidx.browser.customtabs.CustomTabsServiceConnection
import androidx.browser.customtabs.CustomTabsSession
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.ExerciseSessionRecord
import androidx.health.connect.client.records.HeartRateRecord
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
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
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

    private data class BridgeSettings(
        val baseUrl: String,
        val secret: String,
    )

    private data class ClientResolution(
        val client: HealthConnectClient?,
        val status: Int,
    )

    private data class SleepSummary(
        val bedtime: String = "",
        val wakeTime: String = "",
        val hoursSlept: String = "",
        val efficiencyPct: String? = null,
        val deepMin: String? = null,
        val remMin: String? = null,
        val lightMin: String? = null,
        val awakeMin: String? = null,
        val hrvStart: Instant? = null,
        val hrvEnd: Instant? = null,
        val errorMessage: String? = null,
    )

    private data class HeartRateSummary(
        val minBpm: String? = null,
        val avgBpm: String? = null,
        val maxBpm: String? = null,
    )

    private data class HrvResult(
        val hrvMs: String = "",
        val errorMessage: String? = null,
    )

    private data class LaunchPayload(
        val uri: Uri,
        val warningMessage: String? = null,
    )

    private val prefs by lazy {
        getSharedPreferences("daily_reflection_bridge", Context.MODE_PRIVATE)
    }

    private val corePermissions = setOf(
        HealthPermission.getReadPermission(SleepSessionRecord::class),
        HealthPermission.getReadPermission(HeartRateVariabilityRmssdRecord::class),
    )

    private val permissions = corePermissions + setOf(
        HealthPermission.getReadPermission(RestingHeartRateRecord::class),
        HealthPermission.getReadPermission(HeartRateRecord::class),
        HealthPermission.getReadPermission(SkinTemperatureRecord::class),
        HealthPermission.getReadPermission(RespiratoryRateRecord::class),
        HealthPermission.getReadPermission(OxygenSaturationRecord::class),
        HealthPermission.getReadPermission(StepsRecord::class),
        HealthPermission.getReadPermission(ExerciseSessionRecord::class),
    )

    private lateinit var statusText: TextView
    private lateinit var urlInput: EditText
    private lateinit var secretInput: EditText
    private var autoLaunched = false
    private var isReading = false

    @Volatile
    private var cachedHealthConnectClient: HealthConnectClient? = null

    private var customTabsClient: CustomTabsClient? = null
    private var customTabsSession: CustomTabsSession? = null
    private var customTabsConnection: CustomTabsServiceConnection? = null
    private var customTabsBindJob: Job? = null
    private var customTabsBound = false
    private var warmupBaseUrl: String = DEFAULT_BASE_URL

    private val requestPermissions = registerForActivityResult(
        PermissionController.createRequestPermissionResultContract()
    ) { granted ->
        if (granted.isNotEmpty()) {
            statusText.text = "Health Connect access granted (${granted.size}/${permissions.size}). Opening Daily Reflection."
            lifecycleScope.launch {
                val settings = loadSettings()
                if (settings.secret.isNotBlank()) {
                    val client = resolveHealthConnectClient() ?: return@launch
                    readAndOpenReflection(client, settings)
                }
            }
        } else {
            statusText.text = "Health Connect permissions were not granted."
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        buildUi()

        lifecycleScope.launch {
            val settings = loadSettings()
            applyLoadedSettings(settings)

            if (!autoLaunched && settings.secret.isNotBlank()) {
                autoLaunched = true
                val client = resolveHealthConnectClient() ?: return@launch
                val granted = withContext(Dispatchers.IO) {
                    client.permissionController.getGrantedPermissions()
                }
                if (granted.containsAll(corePermissions)) {
                    readAndOpenReflection(client, settings)
                } else {
                    statusText.text = "Tap 'Grant Health Connect Access' once to finish setup."
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        bindCustomTabsServiceAsync()
    }

    override fun onStop() {
        customTabsBindJob?.cancel()
        customTabsBindJob = null
        unbindCustomTabsService()
        super.onStop()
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
            text = "Loading settings..."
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
                val cleanUrl = urlInput.text.toString().trim().trimEnd('/').ifBlank { DEFAULT_BASE_URL }
                val cleanSecret = secretInput.text.toString().trim()
                prefs.edit()
                    .putString(KEY_BASE_URL, cleanUrl)
                    .putString(KEY_BRIDGE_SECRET, cleanSecret)
                    .apply()
                updateWarmupUrl(cleanUrl)
                statusText.text = "Settings saved."
            }
        })

        root.addView(card)
        scroll.addView(root)
        setContentView(scroll)
    }

    private fun applyLoadedSettings(settings: BridgeSettings) {
        if (urlInput.text.isEmpty()) {
            urlInput.setText(settings.baseUrl)
        }
        if (secretInput.text.isEmpty()) {
            secretInput.setText(settings.secret)
        }
        statusText.text = if (settings.secret.isBlank()) {
            "Enter your BRIDGE_API_KEY from Vercel and save, then grant Health Connect access once."
        } else {
            "Tap below to read Sleep & HRV and open your Daily Reflection form."
        }
        updateWarmupUrl(settings.baseUrl)
    }

    private fun updateWarmupUrl(baseUrl: String) {
        if (warmupBaseUrl != baseUrl) {
            warmupBaseUrl = baseUrl
            customTabsSession?.mayLaunchUrl(Uri.parse(baseUrl), null, null)
        }
    }

    private fun bindCustomTabsServiceAsync() {
        if (customTabsBound || customTabsBindJob?.isActive == true) return
        customTabsBindJob = lifecycleScope.launch {
            val packageName = withContext(Dispatchers.IO) {
                CustomTabsClient.getPackageName(this@MainActivity, null)
            } ?: return@launch
            if (!lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) return@launch

            val connection = object : CustomTabsServiceConnection() {
                override fun onCustomTabsServiceConnected(
                    name: ComponentName,
                    client: CustomTabsClient,
                ) {
                    customTabsClient = client
                    client.warmup(0L)
                    val session = client.newSession(null)
                    customTabsSession = session
                    session?.mayLaunchUrl(Uri.parse(warmupBaseUrl), null, null)
                }

                override fun onServiceDisconnected(name: ComponentName) {
                    customTabsClient = null
                    customTabsSession = null
                }
            }
            customTabsConnection = connection
            customTabsBound = try {
                CustomTabsClient.bindCustomTabsService(this@MainActivity, packageName, connection)
            } catch (_: Exception) {
                customTabsConnection = null
                false
            }
        }
    }

    private fun unbindCustomTabsService() {
        if (!customTabsBound) return
        val connection = customTabsConnection
        customTabsBound = false
        customTabsConnection = null
        customTabsClient = null
        customTabsSession = null
        if (connection != null) {
            try {
                unbindService(connection)
            } catch (_: IllegalArgumentException) {
            }
        }
    }

    private fun onOpenClicked() {
        lifecycleScope.launch {
            val settings = loadSettings()
            if (settings.secret.isBlank()) {
                statusText.text = "Please save your BRIDGE_API_KEY first."
                return@launch
            }
            val client = resolveHealthConnectClient() ?: return@launch
            val granted = withContext(Dispatchers.IO) {
                client.permissionController.getGrantedPermissions()
            }
            if (granted.none { it in permissions }) {
                requestPermissions.launch(permissions)
                return@launch
            }
            readAndOpenReflection(client, settings)
        }
    }

    private suspend fun resolveHealthConnectClient(): HealthConnectClient? {
        cachedHealthConnectClient?.let { return it }
        val resolution = withContext(Dispatchers.IO) {
            val status = HealthConnectClient.getSdkStatus(this@MainActivity)
            if (status == HealthConnectClient.SDK_AVAILABLE) {
                val created = HealthConnectClient.getOrCreate(this@MainActivity)
                cachedHealthConnectClient = created
                ClientResolution(created, status)
            } else {
                ClientResolution(null, status)
            }
        }
        if (resolution.client == null) {
            statusText.text = "Health Connect is not available on this device (status ${resolution.status})."
        }
        return resolution.client
    }

    private fun readAndOpenReflection(
        client: HealthConnectClient,
        settings: BridgeSettings,
    ) {
        if (isReading) return
        if (settings.secret.isBlank()) {
            statusText.text = "Please save your BRIDGE_API_KEY first."
            return
        }

        isReading = true
        lifecycleScope.launch {
            try {
                statusText.text = "Reading Sleep & HRV from Health Connect..."
                val payload = withContext(Dispatchers.IO) {
                    collectBiometricsAndBuildUri(client, settings)
                }
                if (payload.warningMessage != null) {
                    statusText.text = payload.warningMessage
                } else {
                    statusText.text = "Opening Daily Reflection..."
                }
                val colorScheme = CustomTabColorSchemeParams.Builder()
                    .setToolbarColor(Color.parseColor("#577023"))
                    .build()
                val customTabsIntent = CustomTabsIntent.Builder(customTabsSession)
                    .setDefaultColorSchemeParams(colorScheme)
                    .build()
                customTabsIntent.launchUrl(this@MainActivity, payload.uri)
            } finally {
                isReading = false
            }
        }
    }

    private suspend fun collectBiometricsAndBuildUri(
        client: HealthConnectClient,
        settings: BridgeSettings,
    ): LaunchPayload = coroutineScope {
        val zone = ZoneId.systemDefault()
        val today = LocalDate.now(zone)
        val queryStart = today.minusDays(1).atTime(12, 0).atZone(zone).toInstant()
        val queryEnd = today.plusDays(1).atStartOfDay(zone).toInstant()
        val defaultHrvStart = today.minusDays(1).atTime(18, 0).atZone(zone).toInstant()
        val dayStart = today.atStartOfDay(zone).toInstant()
        val nowInstant = Instant.now()

        // Wave 1 (parallel): Sleep + RHR + Steps + HR summary + Exercises (independent of sleep bounds)
        val sleepDeferred = async {
            readSleepSummary(client, zone, today, queryStart, queryEnd)
        }
        val rhrDeferred = async {
            readLatestRestingHeartRate(client, dayStart, nowInstant)
        }
        val stepsDeferred = async {
            readDailySteps(client, dayStart, nowInstant)
        }
        val hrDeferred = async {
            readDailyHeartRateSummary(client, dayStart, nowInstant)
        }
        val exercisesDeferred = async {
            readDailyExercises(client, dayStart, nowInstant)
        }

        val sleepSummary = sleepDeferred.await()
        val hrvStart = sleepSummary.hrvStart ?: defaultHrvStart
        val hrvEnd = sleepSummary.hrvEnd ?: queryEnd

        // Wave 2 (parallel): sleep-window biometrics launched immediately once sleep bounds resolve
        val hrvDeferred = async {
            readMedianHrv(client, hrvStart, hrvEnd)
        }
        val skinTempDeferred = async {
            readSkinTempDeltaAvg(client, hrvStart, hrvEnd)
        }
        val respDeferred = async {
            readMeanRespiratoryRate(client, hrvStart, hrvEnd)
        }
        val spo2Deferred = async {
            readMeanSpo2(client, hrvStart, hrvEnd)
        }

        val hrvResult = hrvDeferred.await()
        val rhrBpm = rhrDeferred.await()
        val steps = stepsDeferred.await()
        val hrSummary = hrDeferred.await()
        val exercises = exercisesDeferred.await()
        val skinTempDeltaC = skinTempDeferred.await()
        val respRate = respDeferred.await()
        val spo2Pct = spo2Deferred.await()

        val extraObj = JSONObject()
        sleepSummary.efficiencyPct?.let { extraObj.put("sleep_efficiency_pct", it) }
        sleepSummary.deepMin?.let { extraObj.put("sleep_deep_min", it) }
        sleepSummary.remMin?.let { extraObj.put("sleep_rem_min", it) }
        sleepSummary.lightMin?.let { extraObj.put("sleep_light_min", it) }
        sleepSummary.awakeMin?.let { extraObj.put("sleep_awake_min", it) }
        rhrBpm?.let { extraObj.put("resting_hr_bpm", it) }
        hrSummary.minBpm?.let { extraObj.put("hr_min_bpm", it) }
        hrSummary.avgBpm?.let { extraObj.put("hr_avg_bpm", it) }
        hrSummary.maxBpm?.let { extraObj.put("hr_max_bpm", it) }
        skinTempDeltaC?.let { extraObj.put("skin_temp_delta_c", it) }
        respRate?.let { extraObj.put("respiratory_rate", it) }
        spo2Pct?.let { extraObj.put("spo2_pct", it) }
        steps?.let { extraObj.put("steps", it) }
        exercises?.takeIf { it.isNotBlank() }?.let { extraObj.put("exercises", it) }

        val dateStr = today.toString()
        val ts = (System.currentTimeMillis() / 1000L).toString()
        val extraJson = if (extraObj.length() > 0) extraObj.toString() else ""
        val canonical = if (extraJson.isNotEmpty()) {
            "$ts|$dateStr|${sleepSummary.bedtime}|${sleepSummary.wakeTime}|${sleepSummary.hoursSlept}|${hrvResult.hrvMs}|$extraJson"
        } else {
            "$ts|$dateStr|${sleepSummary.bedtime}|${sleepSummary.wakeTime}|${sleepSummary.hoursSlept}|${hrvResult.hrvMs}"
        }
        val sig = hmacSha256Hex(settings.secret, canonical)

        val uriBuilder = Uri.parse("${settings.baseUrl}/bridge").buildUpon()
            .appendQueryParameter("ts", ts)
            .appendQueryParameter("date", dateStr)
            .appendQueryParameter("bedtime", sleepSummary.bedtime)
            .appendQueryParameter("wake_time", sleepSummary.wakeTime)
            .appendQueryParameter("hours_slept", sleepSummary.hoursSlept)
            .appendQueryParameter("hrv_ms", hrvResult.hrvMs)
        if (extraJson.isNotEmpty()) {
            uriBuilder.appendQueryParameter("extra", extraJson)
        }
        val uri = uriBuilder.appendQueryParameter("sig", sig).build()
        val warning = sleepSummary.errorMessage ?: hrvResult.errorMessage
        LaunchPayload(uri = uri, warningMessage = warning)
    }

    private suspend fun readSleepSummary(
        client: HealthConnectClient,
        zone: ZoneId,
        today: LocalDate,
        queryStart: Instant,
        queryEnd: Instant,
    ): SleepSummary {
        return try {
            val sleepResponse = withTimeoutOrNull(PRIMARY_QUERY_TIMEOUT_MS) {
                client.readRecords(
                    ReadRecordsRequest(
                        recordType = SleepSessionRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(queryStart, queryEnd),
                    )
                )
            } ?: return SleepSummary(errorMessage = "Sleep read timed out; opening form.")

            var anchor: SleepSessionRecord? = null
            var maxDurationMin = Long.MIN_VALUE
            for (session in sleepResponse.records) {
                if (session.endTime.atZone(zone).toLocalDate() == today) {
                    val durMin = Duration.between(session.startTime, session.endTime).toMinutes()
                    if (anchor == null || durMin > maxDurationMin) {
                        anchor = session
                        maxDurationMin = durMin
                    }
                }
            }
            if (anchor == null) return SleepSummary()

            val lookbackCutoff = today.minusDays(1).atTime(SPLIT_SLEEP_LOOKBACK_HOUR, 0).atZone(zone).toInstant()
            val remaining = sleepResponse.records.filterTo(mutableListOf()) {
                it !== anchor && it.endTime >= lookbackCutoff && it.endTime > it.startTime
            }
            val mergedSessions = mutableListOf(anchor)
            var clusterStart = anchor.startTime
            var clusterEnd = anchor.endTime

            while (remaining.isNotEmpty()) {
                var bestIdx = -1
                var bestGapSec = Long.MAX_VALUE
                var bestDurSec = Long.MIN_VALUE
                for (i in remaining.indices) {
                    val cand = remaining[i]
                    val overlapsCluster = mergedSessions.any { seg ->
                        cand.endTime > seg.startTime && cand.startTime < seg.endTime
                    }
                    if (overlapsCluster) continue
                    val gapSec = when {
                        cand.endTime <= clusterStart -> {
                            val diff = Duration.between(cand.endTime, clusterStart).seconds
                            if (diff in 0L..MAX_SPLIT_SLEEP_GAP_SECONDS) diff else null
                        }
                        cand.startTime >= clusterEnd -> {
                            val diff = Duration.between(clusterEnd, cand.startTime).seconds
                            if (diff in 0L..MAX_SPLIT_SLEEP_GAP_SECONDS) diff else null
                        }
                        else -> null
                    } ?: continue
                    val durSec = Duration.between(cand.startTime, cand.endTime).seconds
                    if (gapSec < bestGapSec || (gapSec == bestGapSec && durSec > bestDurSec)) {
                        bestGapSec = gapSec
                        bestDurSec = durSec
                        bestIdx = i
                    }
                }
                if (bestIdx < 0) break
                val picked = remaining.removeAt(bestIdx)
                mergedSessions.add(picked)
                if (picked.startTime < clusterStart) clusterStart = picked.startTime
                if (picked.endTime > clusterEnd) clusterEnd = picked.endTime
            }

            mergedSessions.sortBy { it.startTime }
            val earliestStart = mergedSessions.first().startTime
            val latestEnd = mergedSessions.last().endTime
            val bedtime = earliestStart.atZone(zone).format(HHMM_FORMATTER)
            val wakeTime = latestEnd.atZone(zone).format(HHMM_FORMATTER)
            val totalSeconds = Duration.between(earliestStart, latestEnd).seconds

            var asleepSec = 0L
            var deepSec = 0L
            var remSec = 0L
            var lightSec = 0L
            var awakeSec = 0L
            for (session in mergedSessions) {
                if (session.stages.isNotEmpty()) {
                    for (stage in session.stages) {
                        val sec = Duration.between(stage.startTime, stage.endTime).seconds
                        when (stage.stage) {
                            SleepSessionRecord.STAGE_TYPE_AWAKE,
                            SleepSessionRecord.STAGE_TYPE_AWAKE_IN_BED,
                            SleepSessionRecord.STAGE_TYPE_OUT_OF_BED -> awakeSec += sec
                            else -> {
                                asleepSec += sec
                                when (stage.stage) {
                                    SleepSessionRecord.STAGE_TYPE_DEEP -> deepSec += sec
                                    SleepSessionRecord.STAGE_TYPE_REM -> remSec += sec
                                    SleepSessionRecord.STAGE_TYPE_LIGHT -> lightSec += sec
                                }
                            }
                        }
                    }
                } else {
                    asleepSec += Duration.between(session.startTime, session.endTime).seconds
                }
            }
            for (i in 0 until mergedSessions.size - 1) {
                val gapSec = Duration.between(mergedSessions[i].endTime, mergedSessions[i + 1].startTime).seconds
                if (gapSec > 0L) awakeSec += gapSec
            }

            val hoursSlept = String.format(Locale.US, "%.2f", (asleepSec / 60.0) / 60.0)
            val efficiencyPct = if (totalSeconds > 0) {
                val eff = (asleepSec.toDouble() / totalSeconds.toDouble()) * 100.0
                String.format(Locale.US, "%.1f", eff)
            } else {
                null
            }

            SleepSummary(
                bedtime = bedtime,
                wakeTime = wakeTime,
                hoursSlept = hoursSlept,
                efficiencyPct = efficiencyPct,
                deepMin = if (deepSec > 0) Math.round(deepSec / 60.0).toString() else null,
                remMin = if (remSec > 0) Math.round(remSec / 60.0).toString() else null,
                lightMin = if (lightSec > 0) Math.round(lightSec / 60.0).toString() else null,
                awakeMin = if (awakeSec > 0) Math.round(awakeSec / 60.0).toString() else null,
                hrvStart = earliestStart,
                hrvEnd = latestEnd,
            )
        } catch (ce: CancellationException) {
            throw ce
        } catch (exc: Exception) {
            SleepSummary(errorMessage = "Could not read Sleep: ${exc.message}")
        }
    }

    private suspend fun readMedianHrv(
        client: HealthConnectClient,
        hrvStart: Instant,
        hrvEnd: Instant,
    ): HrvResult {
        return try {
            val hrvResponse = withTimeoutOrNull(PRIMARY_QUERY_TIMEOUT_MS) {
                client.readRecords(
                    ReadRecordsRequest(
                        recordType = HeartRateVariabilityRmssdRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(hrvStart, hrvEnd),
                    )
                )
            } ?: return HrvResult(errorMessage = "HRV read timed out; opening form.")

            val values = ArrayList<Double>(hrvResponse.records.size)
            for (record in hrvResponse.records) {
                val v = record.heartRateVariabilityMillis
                if (v > 0.0) values.add(v)
            }
            if (values.isEmpty()) return HrvResult()
            values.sort()
            val mid = values.size / 2
            val median = if (values.size % 2 == 1) {
                values[mid]
            } else {
                (values[mid - 1] + values[mid]) / 2.0
            }
            HrvResult(hrvMs = String.format(Locale.US, "%.1f", median))
        } catch (ce: CancellationException) {
            throw ce
        } catch (exc: Exception) {
            HrvResult(errorMessage = "Could not read HRV: ${exc.message}")
        }
    }

    private suspend fun readLatestRestingHeartRate(
        client: HealthConnectClient,
        dayStart: Instant,
        nowInstant: Instant,
    ): String? {
        return try {
            val rhrResponse = withTimeoutOrNull(OPTIONAL_QUERY_TIMEOUT_MS) {
                client.readRecords(
                    ReadRecordsRequest(
                        recordType = RestingHeartRateRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(dayStart, nowInstant),
                        ascendingOrder = false,
                        pageSize = 1,
                    )
                )
            } ?: return null
            rhrResponse.records.firstOrNull()?.beatsPerMinute?.toString()
        } catch (ce: CancellationException) {
            throw ce
        } catch (_: Exception) {
            null
        }
    }

    private suspend fun readSkinTempDeltaAvg(
        client: HealthConnectClient,
        hrvStart: Instant,
        hrvEnd: Instant,
    ): String? {
        return try {
            val agg = withTimeoutOrNull(OPTIONAL_QUERY_TIMEOUT_MS) {
                client.aggregate(
                    AggregateRequest(
                        metrics = setOf(SkinTemperatureRecord.TEMPERATURE_DELTA_AVG),
                        timeRangeFilter = TimeRangeFilter.between(hrvStart, hrvEnd),
                    )
                )
            } ?: return null
            val avgDelta = agg[SkinTemperatureRecord.TEMPERATURE_DELTA_AVG] ?: return null
            String.format(Locale.US, "%.2f", avgDelta.inCelsius)
        } catch (ce: CancellationException) {
            throw ce
        } catch (_: Exception) {
            null
        }
    }

    private suspend fun readMeanRespiratoryRate(
        client: HealthConnectClient,
        hrvStart: Instant,
        hrvEnd: Instant,
    ): String? {
        return try {
            val respResponse = withTimeoutOrNull(OPTIONAL_QUERY_TIMEOUT_MS) {
                client.readRecords(
                    ReadRecordsRequest(
                        recordType = RespiratoryRateRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(hrvStart, hrvEnd),
                    )
                )
            } ?: return null
            var sum = 0.0
            var count = 0
            for (record in respResponse.records) {
                if (record.rate > 0.0) {
                    sum += record.rate
                    count++
                }
            }
            if (count > 0) String.format(Locale.US, "%.1f", sum / count) else null
        } catch (ce: CancellationException) {
            throw ce
        } catch (_: Exception) {
            null
        }
    }

    private suspend fun readMeanSpo2(
        client: HealthConnectClient,
        hrvStart: Instant,
        hrvEnd: Instant,
    ): String? {
        return try {
            val spo2Response = withTimeoutOrNull(OPTIONAL_QUERY_TIMEOUT_MS) {
                client.readRecords(
                    ReadRecordsRequest(
                        recordType = OxygenSaturationRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(hrvStart, hrvEnd),
                    )
                )
            } ?: return null
            var sum = 0.0
            var count = 0
            for (record in spo2Response.records) {
                val pct = record.percentage.value
                if (pct > 0.0) {
                    sum += pct
                    count++
                }
            }
            if (count > 0) String.format(Locale.US, "%.1f", sum / count) else null
        } catch (ce: CancellationException) {
            throw ce
        } catch (_: Exception) {
            null
        }
    }

    private suspend fun readDailySteps(
        client: HealthConnectClient,
        dayStart: Instant,
        nowInstant: Instant,
    ): String? {
        return try {
            val agg = withTimeoutOrNull(OPTIONAL_QUERY_TIMEOUT_MS) {
                client.aggregate(
                    AggregateRequest(
                        metrics = setOf(StepsRecord.COUNT_TOTAL),
                        timeRangeFilter = TimeRangeFilter.between(dayStart, nowInstant),
                    )
                )
            } ?: return null
            val stepCount = agg[StepsRecord.COUNT_TOTAL]
            if (stepCount != null && stepCount >= 0L) stepCount.toString() else null
        } catch (ce: CancellationException) {
            throw ce
        } catch (_: Exception) {
            null
        }
    }

    private suspend fun readDailyHeartRateSummary(
        client: HealthConnectClient,
        dayStart: Instant,
        nowInstant: Instant,
    ): HeartRateSummary {
        return try {
            val agg = withTimeoutOrNull(OPTIONAL_QUERY_TIMEOUT_MS) {
                client.aggregate(
                    AggregateRequest(
                        metrics = setOf(
                            HeartRateRecord.BPM_MIN,
                            HeartRateRecord.BPM_AVG,
                            HeartRateRecord.BPM_MAX,
                        ),
                        timeRangeFilter = TimeRangeFilter.between(dayStart, nowInstant),
                    )
                )
            } ?: return HeartRateSummary()
            HeartRateSummary(
                minBpm = agg[HeartRateRecord.BPM_MIN]?.takeIf { it > 0L }?.toString(),
                avgBpm = agg[HeartRateRecord.BPM_AVG]?.takeIf { it > 0L }?.toString(),
                maxBpm = agg[HeartRateRecord.BPM_MAX]?.takeIf { it > 0L }?.toString(),
            )
        } catch (ce: CancellationException) {
            throw ce
        } catch (_: Exception) {
            HeartRateSummary()
        }
    }

    private suspend fun readDailyExercises(
        client: HealthConnectClient,
        dayStart: Instant,
        nowInstant: Instant,
    ): String? {
        return try {
            val response = withTimeoutOrNull(OPTIONAL_QUERY_TIMEOUT_MS) {
                client.readRecords(
                    ReadRecordsRequest(
                        recordType = ExerciseSessionRecord::class,
                        timeRangeFilter = TimeRangeFilter.between(dayStart, nowInstant),
                    )
                )
            } ?: return null
            if (response.records.isEmpty()) return null
            val sorted = response.records.sortedBy { it.startTime }
            val parts = ArrayList<String>(sorted.size)
            for (session in sorted) {
                val label = session.title?.trim()?.takeIf { it.isNotEmpty() }
                    ?: formatExerciseType(session.exerciseType)
                val sec = Duration.between(session.startTime, session.endTime).seconds
                val mins = if (sec > 0L) Math.round(sec / 60.0) else 0L
                parts.add(if (mins > 0L) "$label ${mins}m" else label)
            }
            val summary = parts.joinToString(", ")
            if (summary.length > 200) summary.take(199).trimEnd() + "…" else summary
        } catch (ce: CancellationException) {
            throw ce
        } catch (_: Exception) {
            null
        }
    }

    private fun formatExerciseType(exerciseType: Int): String = when (exerciseType) {
        ExerciseSessionRecord.EXERCISE_TYPE_WALKING -> "Walk"
        ExerciseSessionRecord.EXERCISE_TYPE_RUNNING -> "Run"
        ExerciseSessionRecord.EXERCISE_TYPE_BIKING -> "Bike"
        ExerciseSessionRecord.EXERCISE_TYPE_STRENGTH_TRAINING -> "Strength"
        ExerciseSessionRecord.EXERCISE_TYPE_HIKING -> "Hiking"
        ExerciseSessionRecord.EXERCISE_TYPE_SWIMMING_POOL,
        ExerciseSessionRecord.EXERCISE_TYPE_SWIMMING_OPEN_WATER -> "Swim"
        ExerciseSessionRecord.EXERCISE_TYPE_YOGA -> "Yoga"
        ExerciseSessionRecord.EXERCISE_TYPE_HIGH_INTENSITY_INTERVAL_TRAINING -> "HIIT"
        ExerciseSessionRecord.EXERCISE_TYPE_ELLIPTICAL -> "Elliptical"
        ExerciseSessionRecord.EXERCISE_TYPE_ROWING_MACHINE -> "Rowing"
        ExerciseSessionRecord.EXERCISE_TYPE_PILATES -> "Pilates"
        ExerciseSessionRecord.EXERCISE_TYPE_STAIR_CLIMBING -> "Stairs"
        ExerciseSessionRecord.EXERCISE_TYPE_TENNIS -> "Tennis"
        else -> "Workout"
    }

    private fun hmacSha256Hex(secret: String, data: String): String {
        val mac = Mac.getInstance("HmacSHA256")
        val keySpec = SecretKeySpec(secret.toByteArray(Charsets.UTF_8), "HmacSHA256")
        mac.init(keySpec)
        val raw = mac.doFinal(data.toByteArray(Charsets.UTF_8))
        val out = CharArray(raw.size * 2)
        for (i in raw.indices) {
            val v = raw[i].toInt() and 0xFF
            out[i * 2] = HEX_CHARS[v ushr 4]
            out[i * 2 + 1] = HEX_CHARS[v and 0x0F]
        }
        return String(out)
    }

    private suspend fun loadSettings(): BridgeSettings = withContext(Dispatchers.IO) {
        val baseUrl = (prefs.getString(KEY_BASE_URL, DEFAULT_BASE_URL) ?: DEFAULT_BASE_URL)
            .ifBlank { DEFAULT_BASE_URL }
        val secret = prefs.getString(KEY_BRIDGE_SECRET, "") ?: ""
        BridgeSettings(baseUrl = baseUrl, secret = secret)
    }

    private fun dp(value: Int): Int =
        (value * resources.displayMetrics.density).toInt()

    companion object {
        private const val DEFAULT_BASE_URL = "https://health-adaptor.vercel.app"
        private const val KEY_BASE_URL = "base_url"
        private const val KEY_BRIDGE_SECRET = "bridge_secret"
        private const val PRIMARY_QUERY_TIMEOUT_MS = 5_000L
        private const val OPTIONAL_QUERY_TIMEOUT_MS = 2_000L
        private const val SPLIT_SLEEP_LOOKBACK_HOUR = 18
        private const val MAX_SPLIT_SLEEP_GAP_SECONDS = 4L * 3600L
        private val HHMM_FORMATTER: DateTimeFormatter = DateTimeFormatter.ofPattern("HH:mm", Locale.US)
        private val HEX_CHARS: CharArray = "0123456789abcdef".toCharArray()
    }
}
