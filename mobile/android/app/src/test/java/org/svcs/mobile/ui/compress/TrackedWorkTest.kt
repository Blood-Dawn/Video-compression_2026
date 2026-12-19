package org.svcs.mobile.ui.compress

import androidx.work.WorkInfo
import java.util.UUID
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** S22-005: a new compress screen finds the job that outlived the old one. */
class TrackedWorkTest {

    private fun info(state: WorkInfo.State, id: UUID = UUID.randomUUID()) =
        WorkInfo(id, state, emptySet())

    @Test
    fun aRunningJobIsPickedUpWithoutKnowingItsId() {
        val running = info(WorkInfo.State.RUNNING)
        val old = info(WorkInfo.State.SUCCEEDED)
        assertEquals(running.id, pickTrackedWork(listOf(old, running), trackedId = null)?.id)
    }

    @Test
    fun theTrackedJobsResultStillLands() {
        val mine = info(WorkInfo.State.SUCCEEDED)
        assertEquals(mine.id, pickTrackedWork(listOf(mine), trackedId = mine.id)?.id)
    }

    @Test
    fun anOldFinishedJobIsNotReplayed() {
        assertNull(pickTrackedWork(listOf(info(WorkInfo.State.SUCCEEDED)), trackedId = null))
        assertNull(pickTrackedWork(emptyList(), trackedId = UUID.randomUUID()))
    }

    @Test
    fun aQueuedJobCountsAsRunning() {
        val queued = info(WorkInfo.State.ENQUEUED)
        assertEquals(queued.id, pickTrackedWork(listOf(queued), trackedId = null)?.id)
    }
}
