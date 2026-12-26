package org.svcs.mobile.ui.components

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** The phone must read what the server's encoder writes. */
class BlurHashTest {
    @Test
    fun decodesAFlatColourFromTheServer() {
        val pixels = BlurHash.decode("LAM_9^=0fQ=0|_o1fQo1fQfQfQfQ", 4, 3)!!
        // The same numbers the dashboard's decoder gives for this hash. A corner
        // is a little brighter than the source because of how BlurHash works.
        assertEquals(listOf(222, 45, 45), rgb(pixels[0]))
        assertEquals(listOf(205, 42, 42), rgb(pixels[5]))
    }

    private fun rgb(argb: Int) = listOf(argb shr 16 and 255, argb shr 8 and 255, argb and 255)

    @Test
    fun rejectsJunk() {
        assertNull(BlurHash.decode(""))
        assertNull(BlurHash.decode("not a hash!"))
    }
}
