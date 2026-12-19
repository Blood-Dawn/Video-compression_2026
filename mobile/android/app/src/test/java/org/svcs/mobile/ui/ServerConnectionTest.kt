package org.svcs.mobile.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.svcs.mobile.net.Capabilities
import org.svcs.mobile.net.ProbeResult

/** S21-032: a failed launch probe is explained, and retried when retrying can help. */
class ServerConnectionTest {

    @Test
    fun okHasNoProblem() {
        assertNull(serverProblemFor(ProbeResult.Ok(Capabilities())))
    }

    @Test
    fun revokedPairingAsksForARepair() {
        val p = serverProblemFor(ProbeResult.BadCredential)!!
        assertTrue(p.needsRepair)
        assertTrue(p.message.contains("MORE"))
    }

    @Test
    fun pinMismatchAsksForARepair() {
        val p = serverProblemFor(ProbeResult.Unreachable(
            "java.security.cert.CertificateException: server certificate does not match the pinned fingerprint"))!!
        assertTrue(p.needsRepair)
    }

    @Test
    fun anAsleepServerIsRetried() {
        assertFalse(serverProblemFor(ProbeResult.Unreachable("timeout"))!!.needsRepair)
        assertFalse(serverProblemFor(ProbeResult.RateLimited(30))!!.needsRepair)
    }

    @Test
    fun notSvcsAsksForARepair() {
        assertTrue(serverProblemFor(ProbeResult.NotSvcs("HTTP 404"))!!.needsRepair)
    }

    @Test
    fun retriesBackOffAndHonourRetryAfter() {
        assertEquals(listOf(15L, 30L, 60L, 120L, 240L, 300L, 300L), (0..6).map { retryDelaySeconds(it) })
        assertEquals(600L, retryDelaySeconds(0, retryAfterSeconds = 600))
    }
}
