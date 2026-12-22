package org.svcs.mobile.ui.compress

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ParseMegabytesTest {
    @Test fun commaAndDotBothParse() {
        assertEquals(8.5, parseMegabytes("8,5")!!, 0.0)
        assertEquals(8.5, parseMegabytes("8.5")!!, 0.0)
    }

    @Test fun junkAndNonFiniteAreRejected() {
        for (t in listOf("", "abc", "Infinity", "NaN", "0", "-3")) assertNull(t, parseMegabytes(t))
    }
}
