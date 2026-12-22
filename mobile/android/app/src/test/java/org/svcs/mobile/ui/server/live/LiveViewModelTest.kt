package org.svcs.mobile.ui.server.live

import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.cancel
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.svcs.mobile.net.FakeSvcsApi
import org.svcs.mobile.net.Fetched
import org.svcs.mobile.net.HlsStatus

@OptIn(ExperimentalCoroutinesApi::class)
class LiveViewModelTest {
    private val testDispatcher = StandardTestDispatcher()

    @Before fun setUp() { Dispatchers.setMain(testDispatcher) }
    @After fun tearDown() { Dispatchers.resetMain() }

    @Test
    fun `a late leave does not overwrite a newer attach`() = runTest {
        val fake = FakeSvcsApi().apply {
            playlistReadyResult = false
            hlsStatusResult = Fetched.Ok(HlsStatus(running = true, cameraId = "cam_mobile"))
        }
        val vm = LiveViewModel(fake, ioDispatcher = testDispatcher)
        vm.start("rtsp://cam/stream")
        testDispatcher.scheduler.runCurrent()

        vm.onLeave()
        vm.onAppear()
        testDispatcher.scheduler.runCurrent()
        vm.viewModelScope.cancel()

        assertFalse("state was ${vm.state.value}", vm.state.value is LiveState.Idle)
        assertTrue(vm.state.value is LiveState.Starting)
    }
}
