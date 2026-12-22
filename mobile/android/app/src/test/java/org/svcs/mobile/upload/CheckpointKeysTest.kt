package org.svcs.mobile.upload

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CheckpointKeysTest {
    @Test
    fun camCheckpointsSurviveALibraryClear() {
        assertFalse(DataStoreCheckpointStore.isLibraryKey("seccam_clip1_server_id"))
        assertTrue(DataStoreCheckpointStore.isLibraryKey("0b9e2c1a-1111-2222-3333-444455556666_server_id"))
    }
}
