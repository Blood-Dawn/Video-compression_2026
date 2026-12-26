package org.svcs.mobile.ui.server.live

import androidx.media3.common.PlaybackException
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LiveRejoinTest {
    private var time = 0L
    private val rejoin = LiveRejoin { time }
    private val behind = PlaybackException.ERROR_CODE_BEHIND_LIVE_WINDOW
    private val badStatus = PlaybackException.ERROR_CODE_IO_BAD_HTTP_STATUS

    @Test
    fun rejoinsOnlyWhenThePlayerFellBehind() {
        assertTrue(rejoin.allow(behind, null))
        assertTrue(rejoin.allow(badStatus, 404))
        assertFalse(rejoin.allow(badStatus, 401))
        assertFalse(rejoin.allow(PlaybackException.ERROR_CODE_IO_NETWORK_CONNECTION_FAILED, null))
    }

    @Test
    fun givesUpOnAStreamThatKeepsFailingThenAllowsAgainLater() {
        repeat(LiveRejoin.MAX) { assertTrue(rejoin.allow(behind, null)) }
        assertFalse(rejoin.allow(behind, null))
        time = LiveRejoin.WINDOW_MS + 1
        assertTrue(rejoin.allow(behind, null))
    }
}
