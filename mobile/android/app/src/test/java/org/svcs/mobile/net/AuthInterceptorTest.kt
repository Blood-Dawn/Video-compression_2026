package org.svcs.mobile.net

import java.util.concurrent.TimeUnit
import okhttp3.Call
import okhttp3.Connection
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Interceptor
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AuthInterceptorTest {
    private val auth = AuthInterceptor("tok123", "http://192.168.1.42:5000")

    /** A chain that records the request it was asked to proceed with. */
    private class RecordingChain(private val req: Request) : Interceptor.Chain {
        var sent: Request? = null
        override fun request(): Request = req
        override fun proceed(request: Request): Response {
            sent = request
            return Response.Builder().request(request).protocol(Protocol.HTTP_1_1)
                .code(200).message("OK").build()
        }
        override fun connection(): Connection? = null
        override fun call(): Call = throw UnsupportedOperationException()
        override fun connectTimeoutMillis(): Int = 0
        override fun withConnectTimeout(timeout: Int, unit: TimeUnit) = this
        override fun readTimeoutMillis(): Int = 0
        override fun withReadTimeout(timeout: Int, unit: TimeUnit) = this
        override fun writeTimeoutMillis(): Int = 0
        override fun withWriteTimeout(timeout: Int, unit: TimeUnit) = this
    }

    private fun send(url: String): Request {
        val chain = RecordingChain(Request.Builder().url(url).build())
        auth.intercept(chain)
        return chain.sent!!
    }

    @Test fun tokenGoesToThePairedServer() {
        assertEquals("Bearer tok123", send("http://192.168.1.42:5000/api/status").header("Authorization"))
    }

    @Test fun tokenNeverGoesToAnotherHost() {
        assertNull(send("http://evil.example.com/seg.ts").header("Authorization"))
        assertNull(send("http://evil.example.com/seg.ts").header("X-SVCS-Device-Name"))
    }

    @Test fun tokenNeverGoesToAnotherPortOrScheme() {
        assertNull(send("http://192.168.1.42:8080/seg.ts").header("Authorization"))
        assertNull(send("https://192.168.1.42:5000/seg.ts").header("Authorization"))
    }

    @Test fun hostMatchIgnoresCase() {
        val a = AuthInterceptor("t", "http://MyPC.local:5000/")
        assertTrue(a.isPairedHost("http://mypc.local:5000/x".toHttpUrl()))
        assertFalse(a.isPairedHost("http://mypc.local.evil.com:5000/x".toHttpUrl()))
    }

    @Test fun unparseableBaseUrlSendsNoToken() {
        val a = AuthInterceptor("t", "not a url")
        assertFalse(a.isPairedHost("http://192.168.1.42:5000/".toHttpUrl()))
    }
}
