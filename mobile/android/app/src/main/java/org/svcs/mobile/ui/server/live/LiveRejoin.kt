package org.svcs.mobile.ui.server.live

import androidx.media3.common.PlaybackException

/**
 * Whether a playback error just means the player fell behind the live stream,
 * which jumping back to the newest segment fixes. Gives up after [MAX] jumps
 * within [WINDOW_MS], so a stream that is really broken still says so.
 */
internal class LiveRejoin(private val now: () -> Long = System::currentTimeMillis) {
    private val jumps = ArrayDeque<Long>()

    fun allow(errorCode: Int, httpStatus: Int?): Boolean {
        val fellBehind = errorCode == PlaybackException.ERROR_CODE_BEHIND_LIVE_WINDOW ||
            // The server already deleted the segment the player asked for.
            httpStatus == 404
        if (!fellBehind) return false
        val t = now()
        while (jumps.isNotEmpty() && t - jumps.first() > WINDOW_MS) jumps.removeFirst()
        if (jumps.size >= MAX) return false
        jumps.addLast(t)
        return true
    }

    companion object {
        const val MAX = 5
        const val WINDOW_MS = 60_000L
    }
}
