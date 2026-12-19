package org.svcs.mobile.security

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class InputSafetyTest {
    private val own = setOf("org.svcs.mobile.fileprovider")

    @Test fun acceptsAnotherAppsContentUri() {
        assertTrue(InputSafety.isAcceptableSharedUri("content", "com.android.providers.media.documents", own))
    }

    @Test fun refusesFileUris() {
        assertFalse(InputSafety.isAcceptableSharedUri("file", "", own))
        assertFalse(InputSafety.isAcceptableSharedUri("file", null, own))
    }

    @Test fun refusesOwnFileProvider() {
        assertFalse(InputSafety.isAcceptableSharedUri("content", "org.svcs.mobile.fileprovider", own))
        assertFalse(InputSafety.isAcceptableSharedUri("CONTENT", "ORG.SVCS.MOBILE.FILEPROVIDER", own))
    }

    @Test fun refusesMissingSchemeOrAuthority() {
        assertFalse(InputSafety.isAcceptableSharedUri(null, "x", own))
        assertFalse(InputSafety.isAcceptableSharedUri("content", " ", own))
        assertFalse(InputSafety.isAcceptableSharedUri("http", "example.com", own))
    }

    @Test fun cameraPasswordIsRemoved() {
        assertEquals("rtsp://192.168.1.50/stream1",
            InputSafety.redactCameraUrl("rtsp://admin:hunter2@192.168.1.50/stream1"))
        assertEquals("rtsp://cam.local:554/h264",
            InputSafety.redactCameraUrl("rtsp://user:p@ss@cam.local:554/h264"))
    }

    @Test fun addressWithoutCredentialsIsUnchanged() {
        assertEquals("rtsp://192.168.1.50/stream1", InputSafety.redactCameraUrl("rtsp://192.168.1.50/stream1"))
        assertEquals("/videos/a@b.mp4", InputSafety.redactCameraUrl("/videos/a@b.mp4"))
        assertEquals("0", InputSafety.redactCameraUrl("0"))
    }
}
