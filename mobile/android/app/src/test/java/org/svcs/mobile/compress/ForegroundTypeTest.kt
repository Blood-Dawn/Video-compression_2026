package org.svcs.mobile.compress

import android.content.pm.ServiceInfo
import org.junit.Assert.assertEquals
import org.junit.Test

class ForegroundTypeTest {
    @Test
    fun android14AndOlderUseDataSync() {
        // Android 14 (API 34) rejects a foreground start with no type, and
        // mediaProcessing does not exist there yet.
        for (sdk in 29..34) {
            assertEquals(
                "API $sdk",
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC,
                CompressionWorker.foregroundServiceType(sdk),
            )
        }
    }

    @Test
    fun android15AndNewerUseMediaProcessing() {
        assertEquals(
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROCESSING,
            CompressionWorker.foregroundServiceType(35),
        )
    }
}
