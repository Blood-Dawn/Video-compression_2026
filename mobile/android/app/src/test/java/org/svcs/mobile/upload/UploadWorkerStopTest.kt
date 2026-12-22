package org.svcs.mobile.upload

import androidx.work.WorkInfo
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** S24-050: only a real cancel throws away the staged file and checkpoint. */
class UploadWorkerStopTest {

    @Test
    fun aCancelDiscardsTheUpload() {
        assertTrue(UploadWorker.discardOnStop(WorkInfo.STOP_REASON_CANCELLED_BY_APP))
    }

    @Test
    fun systemStopsKeepItForTheRetry() {
        for (reason in listOf(
            WorkInfo.STOP_REASON_CONSTRAINT_CONNECTIVITY,
            WorkInfo.STOP_REASON_TIMEOUT,
            WorkInfo.STOP_REASON_PREEMPT,
            WorkInfo.STOP_REASON_SYSTEM_PROCESSING,
            WorkInfo.STOP_REASON_UNKNOWN,
        )) {
            assertFalse("reason $reason", UploadWorker.discardOnStop(reason))
        }
    }

    @Test
    fun aCamClipIsRetriedWhenTheTokenReadsAsMissingUntilAttemptsRunOut() {
        assertTrue(UploadWorker.shouldRetryWhenUnpaired(quiet = true, runAttemptCount = 0))
        assertFalse(UploadWorker.shouldRetryWhenUnpaired(quiet = true, runAttemptCount = UploadWorker.MAX_RUN_ATTEMPTS - 1))
        assertFalse(UploadWorker.shouldRetryWhenUnpaired(quiet = false, runAttemptCount = 0))
    }
}
