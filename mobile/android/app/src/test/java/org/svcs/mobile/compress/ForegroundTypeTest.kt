package org.svcs.mobile.compress

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ForegroundTypeTest {
    @Test
    fun mediaProcessingTypeStartsAtApi35() {
        assertFalse(CompressionWorker.usesMediaProcessingType(34))
        assertTrue(CompressionWorker.usesMediaProcessingType(35))
    }
}
