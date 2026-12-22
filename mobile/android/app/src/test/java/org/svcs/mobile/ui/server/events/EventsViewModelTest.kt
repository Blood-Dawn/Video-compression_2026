package org.svcs.mobile.ui.server.events

import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancel
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.svcs.mobile.net.EventItem
import org.svcs.mobile.net.EventsRecent
import org.svcs.mobile.net.FakeSvcsApi
import org.svcs.mobile.net.Fetched
import org.svcs.mobile.net.ZoneLine
import org.svcs.mobile.net.ZoneRect
import org.svcs.mobile.net.ZonesConfig
import org.svcs.mobile.net.ZonesConfigResponse

/**
 * JVM tests for EventsViewModel (ROADMAP 3.1).
 *
 * The refresh loop starts in `start()` (the screen calls it when started), so
 * tests that need the poll call it; `runCurrent()` then lets that first poll
 * execute without advancing into the next 10s cycle.
 *
 * `vm.viewModelScope.cancel()` after the last `runCurrent()` in the tests
 * below is load-bearing, not cleanup theater: the poll loop's `delay(10_000)`
 * is a real pending task on the shared `testDispatcher` scheduler for as
 * long as it's alive, and `runTest {}` tries to drain that scheduler to
 * idle when the test body returns. Since this loop never finishes on its
 * own, that drain never terminates -- confirmed by an actual hang (a
 * `Test worker` thread stuck inside `advanceUntilIdleOr`, tens of millions
 * of iterations deep, never returning) the first time this file's full
 * suite was ever run end-to-end. Cancelling the scope before the test
 * returns removes the pending task so `runTest` can finish normally.
 *
 * Verification status: confirmed passing (all methods) once the cancel
 * above was added; see the matching note in HomeViewModelTest.kt for the
 * same defect in that class's `start()`-driven polling loop.
 *
 * Author: Bloodawn (KheivenD), 2026-09-14 (Fall 3.1).
 */
@OptIn(ExperimentalCoroutinesApi::class)
class EventsViewModelTest {

    private val testDispatcher = StandardTestDispatcher()

    @Before
    fun setUp() {
        Dispatchers.setMain(testDispatcher)
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    @Test
    fun `start refreshes events once immediately`() = runTest {
        val fake = FakeSvcsApi().apply {
            eventsRecentResult = Fetched.Ok(
                EventsRecent(
                    events = listOf(
                        EventItem(kind = "loitering", cameraId = "cam_00", label = "person",
                            geometryId = "zone1", wallTime = "2026-09-14T10:00:00"),
                    ),
                ),
            )
        }
        val vm = EventsViewModel(fake, ioDispatcher = testDispatcher)
        vm.start()
        testDispatcher.scheduler.runCurrent()
        vm.viewModelScope.cancel()  // stop the poll loop before runTest drains the scheduler

        val s = vm.state.value
        assertEquals(1, s.events.size)
        assertEquals("zone1", s.events.first().geometryId)
        assertEquals(1, fake.eventsRecentCount)
    }

    @Test
    fun `unauthorized events surfaces a re-pair message`() = runTest {
        val fake = FakeSvcsApi().apply { eventsRecentResult = Fetched.Unauthorized }
        val vm = EventsViewModel(fake, ioDispatcher = testDispatcher)
        vm.start()
        testDispatcher.scheduler.runCurrent()
        vm.viewModelScope.cancel()  // stop the init loop before runTest drains the scheduler

        assertEquals(
            "The server rejected this device's token. Re-pair under MORE.",
            vm.state.value.error,
        )
    }

    @Test
    fun `with no api, refresh does nothing`() {
        val vm = EventsViewModel(null, ioDispatcher = testDispatcher)
        // init's loop returns immediately (api is null), so this just checks
        // the manual refresh() path is equally inert; state must stay default.
        vm.refresh()
        assertEquals(0, vm.state.value.events.size)
    }

    @Test
    fun `addGeometry ignores a near-zero-size zone rectangle`() {
        val vm = EventsViewModel(null, ioDispatcher = testDispatcher)
        vm.setDrawMode("zone")
        vm.addGeometry(0.1f, 0.1f, 0.105f, 0.6f)  // width ~0.005, below the 0.02 floor
        assertEquals(0, vm.state.value.editorExcludes.size)

        vm.addGeometry(0.1f, 0.1f, 0.4f, 0.6f)
        assertEquals(1, vm.state.value.editorExcludes.size)
    }

    @Test
    fun `addGeometry always accepts a line regardless of size`() {
        val vm = EventsViewModel(null, ioDispatcher = testDispatcher)
        vm.setDrawMode("line")
        vm.addGeometry(0.1f, 0.1f, 0.101f, 0.101f)
        assertEquals(1, vm.state.value.editorLines.size)
    }

    @Test
    fun `loadZones populates the editor from the server`() = runTest {
        val fake = FakeSvcsApi().apply {
            getZonesResult = Fetched.Ok(
                ZonesConfigResponse(
                    cameraId = "cam_00",
                    config = ZonesConfig(lines = listOf(ZoneLine(id = "line1", line = listOf(0.0, 0.0, 1.0, 1.0)))),
                ),
            )
        }
        val vm = EventsViewModel(fake, ioDispatcher = testDispatcher)
        testDispatcher.scheduler.runCurrent()

        vm.onCameraChanged("cam_00")
        vm.loadZones()
        testDispatcher.scheduler.runCurrent()
        vm.viewModelScope.cancel()  // stop the init loop before runTest drains the scheduler

        assertEquals(1, vm.state.value.editorLines.size)
        assertTrue(vm.state.value.editorMessage!!.contains("Loaded"))
    }

    @Test
    fun `saveZones sends the current editor geometry`() = runTest {
        val fake = FakeSvcsApi()
        val vm = EventsViewModel(fake, ioDispatcher = testDispatcher)
        testDispatcher.scheduler.runCurrent()

        vm.onCameraChanged("cam_01")
        vm.setDrawMode("line")
        vm.addGeometry(0.0f, 0.0f, 1.0f, 1.0f)
        vm.saveZones()
        testDispatcher.scheduler.runCurrent()
        vm.viewModelScope.cancel()  // stop the init loop before runTest drains the scheduler

        assertEquals(1, fake.saveZonesCalls.size)
        val (cam, cfg) = fake.saveZonesCalls.first()
        assertEquals("cam_01", cam)
        assertEquals(1, cfg.lines.size)
    }

    @Test
    fun `nothing is fetched until the screen starts the poll`() = runTest {
        val fake = FakeSvcsApi()
        EventsViewModel(fake, ioDispatcher = testDispatcher)
        testDispatcher.scheduler.advanceTimeBy(60_000)
        assertEquals(0, fake.eventsRecentCount)
    }

    @Test
    fun `stop ends the poll and a rejected token ends it too`() = runTest {
        // S22-036, S23-005: the loop used to run for the life of the process.
        val fake = FakeSvcsApi()
        val vm = EventsViewModel(fake, ioDispatcher = testDispatcher)
        vm.start()
        testDispatcher.scheduler.runCurrent()
        vm.stop()
        testDispatcher.scheduler.advanceTimeBy(60_000)
        assertEquals(1, fake.eventsRecentCount)

        fake.eventsRecentResult = Fetched.Unauthorized
        vm.start()
        testDispatcher.scheduler.runCurrent()
        testDispatcher.scheduler.advanceTimeBy(60_000)
        assertEquals(2, fake.eventsRecentCount)
    }

    @Test
    fun `saveZones keeps the desktop's loiter zones and class filter`() = runTest {
        // S22-044: SAVE used to send zones = [], loiter_s = 30, class_filter = [].
        val desktop = ZonesConfig(
            exclude = listOf(listOf(0.0, 0.0, 0.2, 0.2)),
            zones = listOf(ZoneRect(id = "porch", rect = listOf(0.1, 0.1, 0.4, 0.4))),
            loiterS = 45.0,
            classFilter = listOf("person"),
        )
        val fake = FakeSvcsApi().apply {
            getZonesResult = Fetched.Ok(ZonesConfigResponse(cameraId = "cam_02", config = desktop))
        }
        val vm = EventsViewModel(fake, ioDispatcher = testDispatcher)
        vm.onCameraChanged("cam_02")
        vm.loadZones()
        testDispatcher.scheduler.runCurrent()
        vm.setDrawMode("line")
        vm.addGeometry(0.0f, 0.5f, 1.0f, 0.5f)
        vm.saveZones()
        testDispatcher.scheduler.runCurrent()

        val (_, cfg) = fake.saveZonesCalls.single()
        assertEquals(desktop.zones, cfg.zones)
        assertEquals(45.0, cfg.loiterS, 0.0)
        assertEquals(listOf("person"), cfg.classFilter)
        assertEquals(1, cfg.lines.size)
        assertEquals(desktop.exclude, cfg.exclude)
    }

    @Test
    fun `saveZones without a load reads the current config first`() = runTest {
        val fake = FakeSvcsApi().apply {
            getZonesResult = Fetched.Ok(ZonesConfigResponse(
                cameraId = "cam_03", config = ZonesConfig(loiterS = 90.0, classFilter = listOf("car"))))
        }
        val vm = EventsViewModel(fake, ioDispatcher = testDispatcher)
        vm.onCameraChanged("cam_03")
        vm.addGeometry(0.1f, 0.1f, 0.5f, 0.5f)
        vm.saveZones()
        testDispatcher.scheduler.runCurrent()

        val (_, cfg) = fake.saveZonesCalls.single()
        assertEquals(90.0, cfg.loiterS, 0.0)
        assertEquals(listOf("car"), cfg.classFilter)
        assertEquals(1, cfg.exclude.size)
    }

    @Test
    fun `saveZones refuses when the current config cannot be read`() = runTest {
        val fake = FakeSvcsApi().apply { getZonesResult = Fetched.Failed("timeout") }
        val vm = EventsViewModel(fake, ioDispatcher = testDispatcher)
        vm.onCameraChanged("cam_04")
        vm.saveZones()
        testDispatcher.scheduler.runCurrent()

        assertTrue(fake.saveZonesCalls.isEmpty())
        assertTrue(vm.state.value.editorMessage!!.contains("nothing was saved"))
    }

    @Test
    fun `a failed save marks the message as a failure and a good save clears it`() = runTest {
        val fake = FakeSvcsApi()
        val vm = EventsViewModel(fake, ioDispatcher = testDispatcher)
        testDispatcher.scheduler.runCurrent()

        fake.saveZonesResult = Fetched.Failed("boom")
        vm.saveZones()
        testDispatcher.scheduler.runCurrent()
        assertEquals(false, vm.state.value.editorOk)

        fake.saveZonesResult = Fetched.Ok(ZonesConfigResponse())
        vm.saveZones()
        testDispatcher.scheduler.runCurrent()
        vm.viewModelScope.cancel()
        assertEquals(true, vm.state.value.editorOk)
    }

    @Test
    fun `nextLineId skips ids already loaded from the desktop`() {
        assertEquals("line2", nextLineId(emptyList<String>() + "line1"))
        assertEquals("line4", nextLineId(listOf("line1", "line3")))
        assertEquals("line3", nextLineId(listOf("gate", "line1")))
    }
}
