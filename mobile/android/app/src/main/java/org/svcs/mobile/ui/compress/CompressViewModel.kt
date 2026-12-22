package org.svcs.mobile.ui.compress

import android.app.Application
import android.content.ContentResolver
import android.net.Uri
import android.provider.OpenableColumns
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import androidx.work.ExistingWorkPolicy
import androidx.work.WorkInfo
import androidx.work.WorkManager
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.launchIn
import kotlinx.coroutines.flow.onEach
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.svcs.mobile.compress.CompressionMode
import org.svcs.mobile.compress.CompressionWorker
import org.svcs.mobile.compress.MediaProbe
import org.svcs.mobile.compress.QualityPreset
import org.svcs.mobile.compress.QualityPresets
import org.svcs.mobile.compress.SizePreset
import org.svcs.mobile.compress.SizePresets
import org.svcs.mobile.compress.VideoCodecChoice
import org.svcs.mobile.compress.AUDIO_RESERVE_BPS
import org.svcs.mobile.compress.bitrateForTargetSize
import org.svcs.mobile.compress.minimumReachableBytes
import org.svcs.mobile.compress.targetSizeReachable
import org.svcs.mobile.compress.CompressionHistoryStore
import org.svcs.mobile.compress.estimateOutputBytes
import org.svcs.mobile.compress.capToSourceBitrate

enum class JobPhase { IDLE, RUNNING, DONE, FAILED }

data class CompressState(
    val pickedUri: Uri? = null,
    val pickedName: String? = null,
    val pickedSizeBytes: Long = -1,
    val durationMs: Long = 0,
    val mode: CompressionMode = CompressionMode.Quality(QualityPresets.MEDIUM),
    val customSizeText: String = "",
    val codec: VideoCodecChoice = VideoCodecChoice.H265,
    // Fall roadmap Phase 2, opt-in: off by default since it costs a real
    // (bounded) detection pass before the encode even starts.
    val smartCompress: Boolean = false,
    val smartCompressActivityDetected: Boolean? = null,
    /** Regions Smart Compress encoded at higher quality (FEATURE_Roi phones). */
    val roiRegions: Int = 0,
    /** The encoder delivered less than asked (lower resolution or codec). */
    val encoderNote: String? = null,
    /** False when the picked source has no audio track at all. */
    val sourceHasAudio: Boolean = true,
    val removeAudio: Boolean = false,
    /** True while Smart Compress is sampling frames, before encoding. */
    val analyzing: Boolean = false,
    /** Source frame size in display orientation (rotation applied); 0 = unknown. */
    val sourceWidth: Int = 0,
    val sourceHeight: Int = 0,
    /** When the current job was started, for the elapsed/ETA readout. */
    val startedAtMs: Long = 0L,
    val phase: JobPhase = JobPhase.IDLE,
    val progressPercent: Int = 0,
    val outputUri: Uri? = null,
    val outputBytes: Long = -1,
    val usedFallback: Boolean = false,
    val error: String? = null,
)

/**
 * Standalone (server-free) compressor - Fall roadmap Phase 1.
 *
 * Deliberately an [AndroidViewModel]: unlike every other screen's ViewModel
 * in this app, this one needs a ContentResolver and WorkManager, which need
 * a real Context - there's no server API client to inject instead.
 *
 * Author: Bloodawn (KheivenD), 2026-09-22 (Fall roadmap Phase 1).
 */
class CompressViewModel(application: Application) : AndroidViewModel(application) {

    private val _state = MutableStateFlow(CompressState())
    val state: StateFlow<CompressState> = _state.asStateFlow()

    private var activeWorkId: UUID? = null

    fun onVideoPicked(uri: Uri) {
        val resolver = getApplication<Application>().contentResolver
        try {
            resolver.takePersistableUriPermission(
                uri, android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION,
            )
        } catch (_: SecurityException) {
            // Some providers (e.g. a share-sheet one-shot Uri) don't support a
            // persistable grant. The read still works for this session; it
            // just wouldn't survive a process restart mid-pick, which is fine.
        }
        viewModelScope.launch {
            val readable = withContext(Dispatchers.IO) { canRead(resolver, uri) }
            if (!readable) {
                // Say so now, not after the user has picked presets and hit
                // Compress (which is how the 1.0.0-beta emulator run found it).
                _state.update {
                    CompressState(
                        phase = JobPhase.FAILED,
                        error = "SVCS can't read that video. The app that shared it didn't " +
                            "grant access. Try Choose a video instead.",
                    )
                }
                return@launch
            }
            val (name, size, probe) = withContext(Dispatchers.IO) {
                Triple(displayNameOf(resolver, uri), sizeOf(resolver, uri), MediaProbe.probe(getApplication(), uri))
            }
            _state.update {
                it.copy(
                    pickedUri = uri,
                    pickedName = name,
                    pickedSizeBytes = size,
                    durationMs = probe.durationMs,
                    sourceHasAudio = probe.hasAudio,
                    sourceWidth = probe.displayWidth,
                    sourceHeight = probe.displayHeight,
                    phase = JobPhase.IDLE,
                    outputUri = null,
                    error = null,
                )
            }
        }
    }

    fun setQualityPreset(preset: QualityPreset) {
        _state.update { it.copy(mode = CompressionMode.Quality(preset)) }
    }

    fun setSizePreset(preset: SizePreset) {
        _state.update { it.copy(mode = CompressionMode.TargetSize(preset), customSizeText = "") }
    }

    /**
     * Any target size the presets don't cover - a platform we didn't list,
     * or a limit someone was just told directly ("keep it under 8MB").
     * Keeps the raw text around too so the field doesn't clear itself
     * while the user is still typing a decimal.
     */
    fun setCustomSizeText(text: String) {
        val mb = parseMegabytes(text)
        _state.update {
            it.copy(
                customSizeText = text,
                mode = if (mb != null && mb > 0) {
                    CompressionMode.TargetSize(SizePresets.custom(mb))
                } else {
                    it.mode
                },
            )
        }
    }

    fun setCodec(codec: VideoCodecChoice) {
        _state.update { it.copy(codec = codec) }
    }

    private var lastQuality: QualityPreset = QualityPresets.MEDIUM
    private var lastSize: SizePreset = SizePresets.DISCORD_FREE

    /** Quality presets vs. a size limit. Switching back restores the last
     *  choice made on that side instead of resetting it. */
    fun setGoal(sizeLimit: Boolean) {
        _state.update {
            when {
                sizeLimit && it.mode is CompressionMode.Quality -> {
                    lastQuality = it.mode.preset
                    it.copy(mode = CompressionMode.TargetSize(lastSize))
                }
                !sizeLimit && it.mode is CompressionMode.TargetSize -> {
                    lastSize = it.mode.preset
                    it.copy(mode = CompressionMode.Quality(lastQuality), customSizeText = "")
                }
                else -> it
            }
        }
    }

    /** Estimated output size for the current settings, or null without a
     *  known duration. With Smart Compress on this is the upper bound: a
     *  clip with nothing happening comes out around a third smaller. */
    fun estimatedBytes(s: CompressState = _state.value): Long? {
        if (s.durationMs <= 0) return null
        val (videoBps, _, audioBps) = plan(s)
        return estimateOutputBytes(videoBps, audioBps, s.durationMs)
    }

    /** For a size limit this clip is too long to meet, the smallest size
     *  that can be promised; null when the limit is reachable or unknown. */
    fun unreachableLimitMinBytes(s: CompressState = _state.value): Long? {
        val target = (s.mode as? CompressionMode.TargetSize)?.preset ?: return null
        if (s.durationMs <= 0) return null
        // Already under the limit: the source-bitrate cap keeps it there.
        if (s.pickedSizeBytes in 1..target.maxBytes) return null
        val audioBps = if (s.sourceHasAudio && !s.removeAudio) AUDIO_RESERVE_BPS else 0
        if (targetSizeReachable(target, s.durationMs, audioBps)) return null
        return minimumReachableBytes(s.durationMs, audioBps)
    }

    private data class Plan(val videoBps: Int, val maxShortSidePx: Int?, val audioBps: Int)

    private fun plan(s: CompressState): Plan {
        val audioBps = if (s.sourceHasAudio && !s.removeAudio) AUDIO_RESERVE_BPS else 0
        // Mirror CompressionWorker's source-bitrate cap here so the estimate
        // shown before compressing matches what the job will actually produce
        // (see capToSourceBitrate's doc - a flat preset/target above the
        // source's own rate doesn't compress the clip, it grows it).
        fun capped(bps: Int) = capToSourceBitrate(bps, s.pickedSizeBytes, s.durationMs, s.sourceHasAudio)
        return when (val mode = s.mode) {
            is CompressionMode.Quality -> Plan(capped(mode.preset.targetBitrateBps), mode.preset.maxShortSidePx, audioBps)
            // No audio in the output means no audio budget: those bits go
            // to the picture instead of an AAC track that won't exist.
            is CompressionMode.TargetSize -> Plan(
                capped(bitrateForTargetSize(mode.preset, s.durationMs, audioBps = audioBps)),
                mode.preset.maxShortSidePx,
                audioBps,
            )
        }
    }

    data class Lifetime(val videos: Int = 0, val bytesSaved: Long = 0L)

    private val _lifetime = MutableStateFlow(Lifetime())
    /** Totals across every on-device job, for the COMPRESS home stats. */
    val lifetime: StateFlow<Lifetime> = _lifetime.asStateFlow()

    fun refreshLifetime() {
        viewModelScope.launch {
            _lifetime.value = withContext(Dispatchers.IO) {
                val all = CompressionHistoryStore(getApplication()).readAll()
                Lifetime(
                    videos = all.size,
                    bytesSaved = all.sumOf {
                        if (it.originalSizeBytes > 0 && it.outputSizeBytes > 0) {
                            (it.originalSizeBytes - it.outputSizeBytes).coerceAtLeast(0)
                        } else {
                            0L
                        }
                    },
                )
            }
        }
    }

    init {
        refreshLifetime()
        // The job outlives this ViewModel (Back, process death), so follow the
        // unique work itself rather than one request id: a new ViewModel picks
        // a running job back up with its progress, Cancel and result.
        WorkManager.getInstance(getApplication())
            .getWorkInfosForUniqueWorkFlow(CompressionWorker.UNIQUE_WORK_NAME)
            .onEach { infos ->
                pickTrackedWork(infos, activeWorkId)?.let { info ->
                    activeWorkId = info.id
                    applyWorkInfo(info)
                }
            }
            .launchIn(viewModelScope)
    }

    fun setSmartCompress(enabled: Boolean) {
        _state.update { it.copy(smartCompress = enabled) }
    }

    fun setRemoveAudio(enabled: Boolean) {
        _state.update { it.copy(removeAudio = enabled) }
    }

    fun startCompress() {
        val s = _state.value
        val uri = s.pickedUri ?: return
        // The limit would be broken, not met: the screen says so and keeps
        // the button off, and this guards any other caller.
        if (unreachableLimitMinBytes(s) != null) return
        val (bitrateBps, shortSidePx) = plan(s)
        val outputName = "SVCS_${s.pickedName?.substringBeforeLast('.') ?: "compressed"}_" +
            "${System.currentTimeMillis()}.mp4"

        val (modeType, presetLabel) = when (val mode = s.mode) {
            is CompressionMode.Quality -> "QUALITY" to mode.preset.label
            is CompressionMode.TargetSize -> "TARGET_SIZE" to mode.preset.label
        }
        val request = CompressionWorker.buildRequest(
            inputUri = uri,
            outputDisplayName = outputName,
            targetBitrateBps = bitrateBps,
            maxShortSidePx = shortSidePx,
            codec = s.codec,
            originalName = s.pickedName,
            durationMs = s.durationMs,
            modeType = modeType,
            presetLabel = presetLabel,
            smartCompress = s.smartCompress,
            removeAudio = s.removeAudio,
            targetBytes = (s.mode as? CompressionMode.TargetSize)?.preset?.maxBytes ?: 0L,
        )
        activeWorkId = request.id
        _state.update {
            it.copy(
                phase = JobPhase.RUNNING,
                progressPercent = 0,
                error = null,
                analyzing = it.smartCompress,
                smartCompressActivityDetected = null,
                roiRegions = 0,
                encoderNote = null,
                startedAtMs = System.currentTimeMillis(),
            )
        }

        // KEEP, not REPLACE: a job still running (perhaps started before this
        // ViewModel existed) is never cancelled by a second start. The
        // unique-work flow in init reports whichever job is actually running.
        WorkManager.getInstance(getApplication()).enqueueUniqueWork(
            CompressionWorker.UNIQUE_WORK_NAME,
            ExistingWorkPolicy.KEEP,
            request,
        )
    }

    fun cancel() {
        WorkManager.getInstance(getApplication()).cancelUniqueWork(CompressionWorker.UNIQUE_WORK_NAME)
    }

    fun reset() {
        _state.update {
            CompressState(pickedUri = null)
        }
    }

    private fun applyWorkInfo(info: WorkInfo) {
        when (info.state) {
            WorkInfo.State.RUNNING -> {
                val pct = info.progress.getInt(CompressionWorker.KEY_PROGRESS_PERCENT, -1)
                val stage = info.progress.getString(CompressionWorker.KEY_STAGE)
                _state.update {
                    it.copy(
                        phase = JobPhase.RUNNING,
                        progressPercent = if (pct >= 0) pct else it.progressPercent,
                        analyzing = when (stage) {
                            CompressionWorker.STAGE_ANALYZING -> true
                            CompressionWorker.STAGE_ENCODING -> false
                            else -> it.analyzing
                        },
                    )
                }
            }
            WorkInfo.State.SUCCEEDED -> {
                val data = info.outputData
                val outUri = data.getString(CompressionWorker.KEY_OUTPUT_URI)?.let(Uri::parse)
                val smartUsed = data.getBoolean(CompressionWorker.KEY_SMART_COMPRESS_USED, false)
                _state.update {
                    it.copy(
                        phase = JobPhase.DONE,
                        progressPercent = 100,
                        analyzing = false,
                        outputUri = outUri,
                        outputBytes = data.getLong(CompressionWorker.KEY_OUTPUT_BYTES, -1),
                        usedFallback = data.getBoolean(CompressionWorker.KEY_USED_FALLBACK, false),
                        roiRegions = data.getInt(CompressionWorker.KEY_ROI_REGIONS, 0),
                        encoderNote = data.getString(CompressionWorker.KEY_ENCODER_NOTE),
                        smartCompressActivityDetected = if (smartUsed) {
                            data.getBoolean(CompressionWorker.KEY_SMART_COMPRESS_ACTIVITY, true)
                        } else {
                            null
                        },
                    )
                }
                refreshLifetime()
            }
            WorkInfo.State.FAILED -> {
                val msg = info.outputData.getString(CompressionWorker.KEY_ERROR)
                    ?: "Compression failed."
                _state.update { it.copy(phase = JobPhase.FAILED, error = msg, analyzing = false) }
            }
            WorkInfo.State.CANCELLED -> {
                _state.update { it.copy(phase = JobPhase.IDLE, progressPercent = 0, analyzing = false) }
            }
            else -> Unit
        }
    }

    private fun canRead(resolver: ContentResolver, uri: Uri): Boolean = try {
        resolver.openAssetFileDescriptor(uri, "r")?.use { true } ?: false
    } catch (_: Exception) {
        false
    }

    private fun displayNameOf(resolver: ContentResolver, uri: Uri): String? {
        return runCatching {
            resolver.query(uri, null, null, null, null)?.use { cursor ->
                val idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (idx >= 0 && cursor.moveToFirst()) cursor.getString(idx) else null
            }
        }.getOrNull()
    }

    private fun sizeOf(resolver: ContentResolver, uri: Uri): Long {
        return runCatching {
            resolver.query(uri, null, null, null, null)?.use { cursor ->
                val idx = cursor.getColumnIndex(OpenableColumns.SIZE)
                if (idx >= 0 && cursor.moveToFirst()) cursor.getLong(idx) else -1L
            }
        }.getOrNull() ?: -1L
    }
}

/**
 * The compression job the screen should show: the one still running, else
 * the one this screen started (so its result or failure still lands). An
 * old finished job nobody here started is left alone, so opening the app
 * does not replay yesterday's result.
 */
internal fun pickTrackedWork(infos: List<WorkInfo>, trackedId: UUID?): WorkInfo? =
    infos.firstOrNull { !it.state.isFinished }
        ?: trackedId?.let { id -> infos.firstOrNull { it.id == id } }

/** Locale keyboards type "8,5"; null for anything that is not a finite positive number. */
internal fun parseMegabytes(text: String): Double? =
    text.trim().replace(',', '.').toDoubleOrNull()?.takeIf { it.isFinite() && it > 0 }
