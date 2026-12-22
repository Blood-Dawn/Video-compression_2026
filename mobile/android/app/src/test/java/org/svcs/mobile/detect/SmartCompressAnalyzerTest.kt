package org.svcs.mobile.detect

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SmartCompressAnalyzerTest {
    @Test
    fun noDecodableFrameAssumesActivity() {
        assertTrue(SmartCompressAnalyzer.resultFor(0, emptyList()).hasActivity)
    }

    @Test
    fun sampledFramesWithNoBoxesMeanNoActivity() {
        assertFalse(SmartCompressAnalyzer.resultFor(5, emptyList()).hasActivity)
    }
}
