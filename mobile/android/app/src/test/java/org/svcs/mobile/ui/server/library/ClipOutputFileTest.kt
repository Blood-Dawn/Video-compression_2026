package org.svcs.mobile.ui.server.library

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ClipOutputFileTest {
    private val dir = File("/tmp/x/clips")

    private fun stays(name: String) {
        val f = clipOutputFile(dir, name)
        assertEquals("for $name", dir, f.parentFile)
    }

    @Test fun traversalNamesStayInsideTheDirectory() {
        for (n in listOf("../../files/datastore/x.enc", "a/b.mp4.enc", "..", ".", "", "..\\..\\evil.enc", "/etc/passwd")) stays(n)
    }

    @Test fun ordinaryNamesKeepTheirExtension() {
        assertEquals("cam1.mp4", clipOutputFile(dir, "cam1.mp4.enc").name)
        assertEquals("cam1.mp4", clipOutputFile(dir, "cam1.enc").name)
        assertTrue(clipOutputFile(dir, "..").name == "clip.mp4")
    }
}
