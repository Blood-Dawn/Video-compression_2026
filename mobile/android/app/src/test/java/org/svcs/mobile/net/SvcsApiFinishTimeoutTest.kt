package org.svcs.mobile.net

import org.junit.Assert.assertEquals
import org.junit.Test

class SvcsApiFinishTimeoutTest {
    @Test
    fun finishWaitsLongerThanOtherCalls() {
        val api = SvcsApi("http://192.168.1.5:5000", "t")
        assertEquals(10 * 60 * 1000, api.finishHttpClient().readTimeoutMillis)
        assertEquals(15 * 1000, api.httpClient().readTimeoutMillis)
    }
}
