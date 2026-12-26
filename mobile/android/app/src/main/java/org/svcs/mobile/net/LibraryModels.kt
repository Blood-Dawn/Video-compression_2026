package org.svcs.mobile.net

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import org.svcs.mobile.ui.humanBytes

/**
 * Payload shapes for the read-only M2 surfaces.
 *
 * Every field here is pinned server-side by tests/server/test_mobile_client_contract.py
 * and tests/server/test_library_cache.py. A rename on the server must fail in the
 * Python suite, not on a user's phone where it cannot be hot-fixed.
 *
 * Some fields have no reader in the app and exist for the contract test.
 *
 * All fields carry defaults and unknown keys are ignored, so a NEWER server can
 * add fields without breaking an installed app.
 *
 * Author: Bloodawn (KheivenD), 2026-07-19 (M2).
 */

@Serializable
data class LibraryPage(
    val folder: String = "",
    val exists: Boolean = true,
    val total: Int = 0,
    val page: Int = 1,
    @SerialName("page_size") val pageSize: Int = 60,
    val truncated: Boolean = false,
    val extensions: List<String> = emptyList(),
    val videos: List<LibraryItem> = emptyList(),
    val error: String? = null,
)

@Serializable
data class LibraryItem(
    val name: String = "",
    val path: String = "",
    val size: Long = 0,
    val mtime: Double = 0.0,
    /** "original" or "compressed". */
    val kind: String = "original",
    /** Set on compressed items: the original this came from. */
    val source: String? = null,
    /** Set on originals: whether a verified compressed copy exists on disk. */
    val compressed: Boolean = false,
    /** Placeholder colours for the thumbnail (https://blurha.sh), if the server has one. */
    val blurhash: String? = null,
) {
    val isCompressed: Boolean get() = kind == "compressed"

    /** "3.6 MB". Surveillance sizes span KB to GB, so pick the unit. */
    fun humanSize(): String = humanBytes(size)

    /** Leaf name. The server sends a relative subpath for nested files. */
    fun displayName(): String = name.substringAfterLast('/')

    /** Parent folder, or null at the top level. Usually the camera id. */
    fun folderLabel(): String? =
        name.substringBeforeLast('/', "").takeIf { it.isNotEmpty() }
}

@Serializable
data class SystemMetrics(
    val available: Boolean = false,
    @SerialName("cpu_pct") val cpuPct: Double? = null,
    @SerialName("ram_pct") val ramPct: Double? = null,
    @SerialName("ram_used_mb") val ramUsedMb: Long? = null,
    @SerialName("ram_total_mb") val ramTotalMb: Long? = null,
    @SerialName("battery_pct") val batteryPct: Double? = null,
    @SerialName("battery_mins_left") val batteryMinsLeft: Double? = null,
    @SerialName("battery_plugged") val batteryPlugged: Boolean? = null,
    @SerialName("estimated_hrs") val estimatedHrs: Double? = null,
    @SerialName("storage_mb_hr") val storageMbHr: Double? = null,
)

@Serializable
data class StorageStats(
    val available: Boolean = false,
    @SerialName("total_mb") val totalMb: Double = 0.0,
    @SerialName("total_segments") val totalSegments: Int = 0,
    @SerialName("total_duration_hours") val totalDurationHours: Double = 0.0,
    @SerialName("segments_with_targets") val segmentsWithTargets: Int = 0,
    @SerialName("total_roi_detections") val totalRoiDetections: Long = 0,
) {
    fun humanTotal(): String =
        if (totalMb >= 1024) String.format("%.2f GB", totalMb / 1024)
        else String.format("%.0f MB", totalMb)
}

@Serializable
data class PipelineStatus(
    val running: Boolean = false,
    @SerialName("frame_count") val frameCount: Long = 0,
    @SerialName("segment_count") val segmentCount: Long = 0,
    @SerialName("total_frames") val totalFrames: Long = 0,
    @SerialName("progress_pct") val progressPct: Double? = null,
    @SerialName("eta_seconds") val etaSeconds: Double? = null,
    val fps: Double? = null,
    @SerialName("elapsed_seconds") val elapsedSeconds: Double? = null,
    val error: String? = null,
)

/** Result of a fetch, in the terms the UI renders. Never an exception. */
sealed interface Fetched<out T> {
    data class Ok<T>(val value: T) : Fetched<T>
    data object Unauthorized : Fetched<Nothing>
    data class Failed(val detail: String) : Fetched<Nothing>
}

@Serializable
data class Savings(
    val measured: MeasuredSavings = MeasuredSavings(),
    val recorded: RecordedTotals = RecordedTotals(),
)

/**
 * Real source-versus-output bytes, for files compressed from an existing file.
 * This is the only place a compression ratio may honestly be shown.
 */
@Serializable
data class MeasuredSavings(
    val files: Int = 0,
    @SerialName("source_bytes") val sourceBytes: Long = 0,
    @SerialName("output_bytes") val outputBytes: Long = 0,
    @SerialName("saved_bytes") val savedBytes: Long = 0,
    val ratio: Double? = null,
    @SerialName("saved_pct") val savedPct: Double? = null,
)

/**
 * What the recording pipeline has written. Carries NO ratio on purpose: a live
 * capture has no source file, so any "x smaller" would need an invented
 * denominator. See src/surveillance/server/routes/savings_bp.py.
 */
@Serializable
data class RecordedTotals(
    val segments: Int = 0,
    @SerialName("output_bytes") val outputBytes: Long = 0,
    @SerialName("duration_hours") val durationHours: Double = 0.0,
)

/**
 * GET /api/hls/status (M3).
 *
 * input_source is REDACTED server-side: an RTSP URL usually carries the
 * camera's password, and this route is readable with a device token. Treat the
 * value as display text only; it is not a working URL.
 */
@Serializable
data class HlsStatus(
    val running: Boolean = false,
    @SerialName("camera_id") val cameraId: String? = null,
    @SerialName("input_source") val inputSource: String? = null,
    @SerialName("ingest_latency_s") val ingestLatencyS: Double? = null,
    @SerialName("latency_avg_s") val latencyAvgS: Double? = null,
    val error: String? = null,
)

/** GET /api/events/recent - behavior events (R6 Track A). */
@Serializable
data class EventsRecent(
    val events: List<EventItem> = emptyList(),
    @SerialName("output_dir") val outputDir: String = "",
)

@Serializable
data class EventItem(
    val kind: String = "",
    @SerialName("camera_id") val cameraId: String = "",
    val label: String = "",
    @SerialName("geometry_id") val geometryId: String = "",
    val direction: String? = null,
    val t: Double = 0.0,
    @SerialName("wall_time") val wallTime: String = "",
    @SerialName("dwell_s") val dwellS: Double? = null,
    @SerialName("track_id") val trackId: Int = 0,
) {
    fun headline(): String {
        val who = label.ifBlank { "object" }
        return when (kind) {
            "line_crossing" ->
                "$who crossed $geometryId" + (direction?.let { " heading $it" } ?: "")
            "loitering" ->
                "$who loitering at $geometryId" +
                    (dwellS?.let { " for ${it.toInt()}s" } ?: "")
            else -> "$kind at $geometryId"
        }
    }
}

/** GET/POST /api/zones - per-camera zones config (R6 Track A editor). */
@Serializable
data class ZonesConfigResponse(
    @SerialName("camera_id") val cameraId: String = "",
    val config: ZonesConfig = ZonesConfig(),
)

@Serializable
data class ZonesConfig(
    val exclude: List<List<Double>> = emptyList(),
    val lines: List<ZoneLine> = emptyList(),
    val zones: List<ZoneRect> = emptyList(),
    @SerialName("loiter_s") val loiterS: Double = 30.0,
    @SerialName("class_filter") val classFilter: List<String> = emptyList(),
)

@Serializable
data class ZoneLine(val id: String = "", val line: List<Double> = emptyList())

@Serializable
data class ZoneRect(val id: String = "", val rect: List<Double> = emptyList())

/** GET /api/library/meta - per-video metrics (0.8.0). Raw ffprobe keys. */
@Serializable
data class VideoMeta(
    val name: String = "",
    val size: Long = 0,
    @SerialName("codec_name") val codec: String = "",
    val width: String = "",
    val height: String = "",
    @SerialName("r_frame_rate") val frameRate: String = "",
    val duration: String = "",
) {
    fun humanDuration(): String {
        val s = duration.toDoubleOrNull() ?: return "?"
        val m = (s / 60).toInt()
        return if (m > 0) "${m}m ${(s % 60).toInt()}s" else "${s.toInt()}s"
    }

    fun humanFps(): String {
        val parts = frameRate.split("/")
        val num = parts.getOrNull(0)?.toDoubleOrNull() ?: return "?"
        val den = parts.getOrNull(1)?.toDoubleOrNull() ?: 1.0
        return if (den > 0) "%.0f fps".format(num / den) else "?"
    }
}

/** R6 Track B: chunked resumable upload shapes. */
@Serializable
data class UploadBegin(
    @SerialName("upload_id") val uploadId: String = "",
    val offset: Long = 0,
    @SerialName("chunk_hint") val chunkHint: Int = 1048576,
)

@Serializable
data class UploadOffset(val offset: Long = 0)

@Serializable
data class UploadFinish(
    val ok: Boolean = false,
    val path: String = "",
    val filename: String = "",
    /** Auto compress on the desktop is watching the folder this landed in. */
    @SerialName("server_compresses") val serverCompresses: Boolean = false,
)

/** Chunk POST outcome; Conflict carries the server's REAL offset (resume). */
sealed interface ChunkResult {
    data class Ok(val offset: Long) : ChunkResult
    data class Conflict(val offset: Long) : ChunkResult
    data object Unauthorized : ChunkResult
    data class Failed(val detail: String) : ChunkResult
}

/** GET /api/library/encrypted - clips the phone can download and open locally. */
@Serializable
data class EncryptedClip(
    val name: String = "",
    val path: String = "",
    val size: Long = 0,
    val mtime: Double = 0.0,
)

@Serializable
data class EncryptedClips(
    val items: List<EncryptedClip> = emptyList(),
    val count: Int = 0,
    val folder: String = "",
)

/** GET /api/jobs/recent - the M5 notifier watches the newest entry. */
@Serializable
data class JobsRecent(val jobs: List<JobEntry> = emptyList())

@Serializable
data class JobEntry(
    val kind: String = "",
    val label: String = "",
    val status: String = "",
    @SerialName("ended_at") val endedAt: Double? = null,
)

/**
 * GET /api/setup/state - the phone reads the server's chosen save folder so
 * the OUTPUTS shortcut can jump straight to where compressions land.
 */
@Serializable
data class SetupState(
    @SerialName("setup_complete") val setupComplete: Boolean = false,
    @SerialName("output_dir") val outputDir: String = "",
    @SerialName("encrypted_dir") val encryptedDir: String = "",
    @SerialName("library_folder") val libraryFolder: String = "",
    @SerialName("default_output_dir") val defaultOutputDir: String = "",
) {
    /** The folder compress jobs write to, with the neutral fallback. */
    fun effectiveOutputDir(): String = outputDir.ifBlank { defaultOutputDir }
}

/** Outcome of the M4 compress-from-phone action. */
sealed interface StartCompressResult {
    data object Started : StartCompressResult
    /** The server encodes one job at a time and one is already running. */
    data object Busy : StartCompressResult
    data object Unauthorized : StartCompressResult
    data class Failed(val detail: String) : StartCompressResult
}

/**
 * Extensions Android can demux for in-app playback (M4). Mirrors the repo's
 * BROWSER_PLAYABLE_EXTS idea: compressed outputs are always mp4, so they play;
 * vendor originals (.dav, .g64, raw .264, ...) are thumbnail-only by design
 * (MOBILE-ARCHITECTURE "What not to build").
 */
val PLAYABLE_EXTS = setOf("mp4", "m4v", "mkv", "mov", "webm", "ts")

fun LibraryItem.isPlayable(): Boolean =
    name.substringAfterLast('.', "").lowercase() in PLAYABLE_EXTS

/** Outcome of POST /api/hls/start, in the terms the UI has to render. */
sealed interface HlsStartResult {
    data object Started : HlsStartResult
    /**
     * The server already has a stream running. There is one process-wide slot,
     * so this is a normal outcome, not a failure: watch what is already there.
     */
    data object AlreadyRunning : HlsStartResult
    data object Unauthorized : HlsStartResult
    data class Failed(val detail: String) : HlsStartResult
}

/**
 * GET and POST /api/push/config (R6 Track C: closed-app push).
 *
 * These settings live on the SERVER, because the server is what posts to the
 * ntfy topic. This app edits them remotely rather than keeping a local copy.
 * The server answers with ``has_token`` and never the token itself, so the
 * phone can edit a secret it is never given.
 */
@Serializable
data class PushConfigResponse(
    val config: PushConfig = PushConfig(),
    val error: String? = null,
)

@Serializable
data class PushConfig(
    val enabled: Boolean = false,
    @SerialName("topic_url") val topicUrl: String = "",
    @SerialName("on_jobs") val onJobs: Boolean = true,
    @SerialName("on_events") val onEvents: Boolean = true,
    val priority: String = "",
    @SerialName("has_token") val hasToken: Boolean = false,
)

/** POST /api/push/test. A failed test is a normal answer, not an error. */
@Serializable
data class PushTestResult(
    val ok: Boolean = false,
    val detail: String = "",
)
