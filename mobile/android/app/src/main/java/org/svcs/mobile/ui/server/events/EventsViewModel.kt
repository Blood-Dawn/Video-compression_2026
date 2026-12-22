package org.svcs.mobile.ui.server.events

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.svcs.mobile.net.EventItem
import org.svcs.mobile.net.Fetched
import org.svcs.mobile.net.SvcsApiClient
import org.svcs.mobile.net.ZoneLine
import org.svcs.mobile.net.ZonesConfig

data class EventsState(
    val events: List<EventItem> = emptyList(),
    val error: String? = null,
    // Editor half.
    val editorCamera: String = "cam_00",
    val drawMode: String = "zone",           // "zone" | "line"
    val editorExcludes: List<List<Double>> = emptyList(),
    val editorLines: List<ZoneLine> = emptyList(),
    val editorMessage: String? = null,
    /** False when [editorMessage] reports a failure. */
    val editorOk: Boolean = true,
    /** The full config last loaded for [loadedCamera]. SAVE replaces the
     *  server's whole config, so it starts from this and changes only the
     *  excludes and lines the phone edits. */
    val loadedConfig: ZonesConfig? = null,
    val loadedCamera: String? = null,
)

/**
 * EVENTS tab logic (R6 Track A): a 10s poll of /api/events/recent while the
 * screen is started, plus the zone-editor state that GETs and POSTs
 * /api/zones.
 *
 * Author: Bloodawn (KheivenD), 2026-08-17 (R6 Track A).
 */
class EventsViewModel(
    private val api: SvcsApiClient?,
    /** Overridden in tests so a fetch resolves on the test's virtual clock. */
    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO,
) : ViewModel() {

    private val _state = MutableStateFlow(EventsState())
    val state: StateFlow<EventsState> = _state.asStateFlow()

    private var pollJob: Job? = null

    /** Polls while the screen is started. A rejected token ends the poll,
     *  since each retry counts toward the server's failed-login lockout. */
    fun start() {
        if (pollJob?.isActive == true) return
        val client = api ?: return
        pollJob = viewModelScope.launch {
            while (isActive) {
                if (fetchEvents(client) == Fetched.Unauthorized) break
                delay(10_000)
            }
        }
    }

    fun stop() {
        pollJob?.cancel()
        pollJob = null
    }

    fun refresh() {
        val client = api ?: return
        viewModelScope.launch { fetchEvents(client) }
    }

    private suspend fun fetchEvents(client: SvcsApiClient): Fetched<*> {
        val r = withContext(ioDispatcher) { client.eventsRecent(100) }
        _state.update { s ->
            when (r) {
                is Fetched.Ok -> s.copy(events = r.value.events, error = null)
                Fetched.Unauthorized -> s.copy(
                    error = "The server rejected this device's token. Re-pair under MORE.")
                is Fetched.Failed -> s.copy(
                    error = "Could not reach the server. ${r.detail}")
            }
        }
        return r
    }

    // ── editor ───────────────────────────────────────────────────────────

    fun onCameraChanged(v: String) =
        _state.update { it.copy(editorCamera = v, editorMessage = null) }

    fun setDrawMode(mode: String) = _state.update { it.copy(drawMode = mode) }

    fun clearGeometry() = _state.update {
        it.copy(editorExcludes = emptyList(), editorLines = emptyList(),
            editorMessage = null)
    }

    fun addGeometry(x1: Float, y1: Float, x2: Float, y2: Float) {
        val q = listOf(x1.toDouble(), y1.toDouble(), x2.toDouble(), y2.toDouble())
            .map { it.coerceIn(0.0, 1.0) }
        val isLine = _state.value.drawMode == "line"
        // Tiny accidental taps are not zones (lines may be short on one axis).
        if (!isLine && (kotlin.math.abs(q[2] - q[0]) < 0.02 ||
                kotlin.math.abs(q[3] - q[1]) < 0.02)) {
            return
        }
        _state.update { s ->
            if (isLine) {
                s.copy(editorLines = s.editorLines +
                    ZoneLine(id = nextLineId(s.editorLines.map { it.id }), line = q))
            } else {
                s.copy(editorExcludes = s.editorExcludes + listOf(q))
            }
        }
    }

    fun loadZones() {
        val client = api ?: return
        val cam = _state.value.editorCamera.trim()
        if (cam.isBlank()) return
        viewModelScope.launch {
            val r = withContext(ioDispatcher) { client.getZones(cam) }
            _state.update { s ->
                when (r) {
                    is Fetched.Ok -> s.copy(
                        editorExcludes = r.value.config.exclude,
                        editorLines = r.value.config.lines,
                        loadedConfig = r.value.config,
                        loadedCamera = cam,
                        editorOk = true,
                        editorMessage = "Loaded ${r.value.config.exclude.size} zone(s), " +
                            "${r.value.config.lines.size} line(s) for $cam.")
                    Fetched.Unauthorized -> s.copy(
                        editorMessage = "Token rejected. Re-pair under MORE.", editorOk = false)
                    is Fetched.Failed -> s.copy(
                        editorMessage = "Load failed: ${r.detail}", editorOk = false)
                }
            }
        }
    }

    fun saveZones() {
        val client = api ?: return
        val s0 = _state.value
        val cam = s0.editorCamera.trim()
        if (cam.isBlank()) return
        viewModelScope.launch {
            // Start from the server's current config so loiter zones, the
            // loiter time and the class filter set on the desktop survive.
            val base = if (s0.loadedCamera == cam && s0.loadedConfig != null) {
                s0.loadedConfig
            } else {
                when (val current = withContext(ioDispatcher) { client.getZones(cam) }) {
                    is Fetched.Ok -> current.value.config
                    Fetched.Unauthorized -> {
                        _state.update { it.copy(editorMessage = "Token rejected. Re-pair under MORE.", editorOk = false) }
                        return@launch
                    }
                    is Fetched.Failed -> {
                        _state.update {
                            it.copy(editorMessage = "Could not read the current zones for $cam, " +
                                "so nothing was saved. ${current.detail}",
                                editorOk = false)
                        }
                        return@launch
                    }
                }
            }
            val cfg = base.copy(exclude = s0.editorExcludes, lines = s0.editorLines)
            val r = withContext(ioDispatcher) { client.saveZones(cam, cfg) }
            _state.update { s ->
                when (r) {
                    is Fetched.Ok -> s.copy(
                        editorMessage = "Saved for $cam. Applies to the next run.",
                        editorOk = true,
                        loadedConfig = cfg,
                        loadedCamera = cam)
                    Fetched.Unauthorized -> s.copy(
                        editorMessage = "Token rejected. Re-pair under MORE.", editorOk = false)
                    is Fetched.Failed -> s.copy(
                        editorMessage = "Save failed: ${r.detail}", editorOk = false)
                }
            }
        }
    }
}

/** First "lineN" not already taken; ids loaded from the desktop can be arbitrary. */
internal fun nextLineId(existing: List<String>): String {
    var n = existing.size + 1
    while ("line$n" in existing) n++
    return "line$n"
}
