package org.svcs.mobile.ui

import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestDispatcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test
import org.svcs.mobile.net.EventItem
import org.svcs.mobile.net.EventsRecent
import org.svcs.mobile.net.FakeSvcsApi
import org.svcs.mobile.net.Fetched
import org.svcs.mobile.net.JobEntry
import org.svcs.mobile.net.JobsRecent

class ShellPollerTest {
    private val notes = mutableListOf<String>()

    private suspend fun FakeSvcsApi.poll(state: ShellPollState, d: TestDispatcher) =
        pollShellOnce(
            this, state, d,
            notifyJob = { label, _, _ -> notes += "job:$label" },
            notifyEvent = { notes += "event:$it" },
        )

    @Test
    fun aRejectedTokenStopsTheRoundBeforeTheSecondRequest() = runTest {
        val api = FakeSvcsApi()
        api.jobsRecentResult = Fetched.Unauthorized
        val step = api.poll(ShellPollState(), StandardTestDispatcher(testScheduler))
        assertEquals(PollStep.Unauthorized, step)
        assertEquals(0, api.eventsRecentCount)
    }

    @Test
    fun aRejectedEventsFeedAlsoReportsUnauthorized() = runTest {
        val api = FakeSvcsApi()
        api.eventsRecentResult = Fetched.Unauthorized
        assertEquals(PollStep.Unauthorized, api.poll(ShellPollState(), StandardTestDispatcher(testScheduler)))
    }

    @Test
    fun firstResultBaselinesAndALaterNewJobNotifies() = runTest {
        val api = FakeSvcsApi()
        val state = ShellPollState()
        val d = StandardTestDispatcher(testScheduler)
        api.jobsRecentResult = Fetched.Ok(JobsRecent(listOf(JobEntry(label = "old", status = "done", endedAt = 1.0))))
        api.poll(state, d)
        assertEquals(emptyList<String>(), notes)
        api.jobsRecentResult = Fetched.Ok(JobsRecent(listOf(JobEntry(label = "new", status = "done", endedAt = 2.0))))
        api.eventsRecentResult = Fetched.Ok(EventsRecent(listOf(EventItem(kind = "loitering", geometryId = "z", wallTime = "t1"))))
        assertEquals(PollStep.Continue, api.poll(state, d))
        assertEquals(listOf("job:new", "event:object loitering at z"), notes)
    }
}
