package org.svcs.mobile.net

import java.net.ServerSocket
import java.security.KeyStore
import java.security.cert.X509Certificate
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLHandshakeException
import javax.net.ssl.SSLServerSocket
import kotlin.concurrent.thread
import okhttp3.OkHttpClient
import okhttp3.Request
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * S25-014: PinnedTls.apply, the code that wires the pin into OkHttp, checked
 * through a real TLS handshake against a local server. The keystores in
 * src/test/resources/tls are throwaway self-signed certificates made for
 * this test (password "testpass"); expired.p12 was valid for one day only.
 */
class PinnedTlsHandshakeTest {

    private val servers = mutableListOf<ServerSocket>()

    @After
    fun closeServers() {
        servers.forEach { runCatching { it.close() } }
    }

    private fun keyStore(name: String): KeyStore =
        KeyStore.getInstance("PKCS12").apply {
            PinnedTlsHandshakeTest::class.java.getResourceAsStream("/tls/$name.p12")!!.use { load(it, PASS) }
        }

    private fun certOf(name: String) =
        keyStore(name).getCertificate("server") as X509Certificate

    /** An HTTPS server on 127.0.0.1 presenting [name]'s certificate. */
    private fun serve(name: String): Int {
        val kmf = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm())
        kmf.init(keyStore(name), PASS)
        val ctx = SSLContext.getInstance("TLS").apply { init(kmf.keyManagers, null, null) }
        val server = ctx.serverSocketFactory.createServerSocket(0, 5,
            java.net.InetAddress.getLoopbackAddress()) as SSLServerSocket
        servers += server
        thread(isDaemon = true) {
            while (!server.isClosed) {
                val sock = runCatching { server.accept() }.getOrNull() ?: break
                runCatching {
                    sock.use {
                        it.getInputStream().bufferedReader().readLine()
                        it.getOutputStream().write(
                            "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok".toByteArray())
                    }
                }
            }
        }
        return server.localPort
    }

    private fun get(fingerprint: String?, port: Int): Int {
        val client = PinnedTls.apply(OkHttpClient.Builder(), fingerprint).build()
        return client.newCall(Request.Builder().url("https://127.0.0.1:$port/").build())
            .execute().use { it.code }
    }

    @Test
    fun theMatchingPinConnects() {
        val port = serve("good")
        assertEquals(200, get(PinnedTls.fingerprintOf(certOf("good")), port))
    }

    @Test
    fun aDifferentCertificateFailsTheHandshake() {
        val port = serve("other")
        assertThrows(SSLHandshakeException::class.java) {
            get(PinnedTls.fingerprintOf(certOf("good")), port)
        }
    }

    @Test
    fun aMismatchIsRecognisedAsAPinMismatchAndMapsToARepair() {
        val port = serve("other")
        val e = assertThrows(SSLHandshakeException::class.java) {
            get(PinnedTls.fingerprintOf(certOf("good")), port)
        }
        assertTrue(PinnedTls.isPinMismatch(e))
        val problem = org.svcs.mobile.ui.serverProblemFor(
            ProbeResult.Unreachable(PinnedTls.PIN_MISMATCH_DETAIL))!!
        assertTrue(problem.needsRepair)
    }

    @Test
    fun anExpiredCertificateWithTheRightPinIsRefused() {
        val port = serve("expired")
        assertThrows(SSLHandshakeException::class.java) {
            get(PinnedTls.fingerprintOf(certOf("expired")), port)
        }
    }

    @Test
    fun noPinOrABadPinLeavesSystemTrustInPlace() {
        // System trust does not know the self-signed certificate, so these
        // fail: proof that no pin (and no trust-all fallback) was applied.
        val port = serve("good")
        for (fp in listOf(null, "zz", "")) {
            assertThrows(SSLHandshakeException::class.java) { get(fp, port) }
        }
    }

    private companion object {
        val PASS = "testpass".toCharArray()
    }
}
