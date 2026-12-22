package org.svcs.mobile.compress

import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import java.io.File
import kotlin.concurrent.thread

@RunWith(RobolectricTestRunner::class)
class CompressionHistoryStoreTest {
    @get:Rule val tmp = TemporaryFolder()

    private fun record(i: Int) = CompressionRecord(
        outputUri = "content://out/$i", outputDisplayName = "o$i.mp4", originalName = null,
        originalSizeBytes = 10, outputSizeBytes = 5, durationMs = 1000, timestampMs = i.toLong(),
        codecMime = "video/hevc", modeType = "QUALITY", presetLabel = "p", usedFallback = false,
    )

    @Test
    fun appendsFromSeparateInstancesAreAllKept() {
        val file = File(tmp.root, "compression_history.json")
        val threads = (0 until 4).map { t ->
            thread {
                val store = CompressionHistoryStore(file)
                repeat(10) { store.append(record(t * 10 + it)) }
            }
        }
        threads.forEach { it.join() }
        assertEquals(40, CompressionHistoryStore(file).readAll().size)
    }

    @Test
    fun noTempFileLeftBehind() {
        val file = File(tmp.root, "compression_history.json")
        CompressionHistoryStore(file).append(record(1))
        assertEquals(listOf("compression_history.json"), tmp.root.list()!!.toList())
    }
}
