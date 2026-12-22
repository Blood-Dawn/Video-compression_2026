package org.svcs.mobile.ui.server.settings

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.svcs.mobile.data.TokenCipher
import org.svcs.mobile.data.TokenStore
import org.svcs.mobile.net.Capabilities
import org.svcs.mobile.net.FakeSvcsApi
import org.svcs.mobile.net.ProbeResult

/**
 * JVM tests for the pairing screen's ServerSettingsViewModel (ROADMAP 3.1).
 *
 * Runs under Robolectric only because the ViewModel is an AndroidViewModel
 * backed by TokenStore, which needs a real Context (DataStore). The pairing/probe logic itself never opens a socket: the
 * `apiFactory` constructor hook added for this task substitutes a
 * FakeSvcsApi for the real one.
 *
 * Until 2026-09-24 one to three of these 8 cases failed per run, varying
 * with timing: TokenStore reached for AndroidKeyStore (Robolectric has none),
 * init's settings load could land after a test typed a URL, and DataStore
 * state leaked between cases. The test now injects an in-memory TokenCipher,
 * waits for init and saves to finish, and resets the store before each case.
 * All 8 pass consistently (checked over 8 consecutive reruns).
 *
 * Author: Bloodawn (KheivenD), 2026-09-14 (Fall 3.1); deflaked 2026-09-24.
 */
@OptIn(ExperimentalCoroutinesApi::class)
@RunWith(RobolectricTestRunner::class)
class ServerSettingsViewModelTest {

    private val testDispatcher = StandardTestDispatcher()

    @Before
    fun setUp() {
        Dispatchers.setMain(testDispatcher)
        // DataStore is a real file under Robolectric and outlives a test case,
        // so a pairing saved by one test used to leak into the next.
        runBlocking {
            TokenStore(RuntimeEnvironment.getApplication(), InMemoryCipher).apply {
                setPairing("", "", null)  // drops a fingerprint a previous case saved
                clearToken()
                setServerUrl("")
                setAutoCompressUpload(true)
            }
        }
    }

    @After
    fun tearDown() {
        Dispatchers.resetMain()
    }

    /**
     * Stand-in for the Keystore cipher, which Robolectric cannot provide
     * (every token write threw KeyStoreException, and 1 or 2 of these cases
     * failed per run depending on timing). It only has to round-trip; the
     * real AES-GCM path is covered on a device by TokenStorePersistenceTest.
     */
    private object InMemoryCipher : TokenCipher {
        override fun encrypt(plain: String) = "test:" + plain
        override fun decrypt(blob: String): String {
            require(blob.startsWith("test:")) { "not written by this cipher" }
            return blob.removePrefix("test:")
        }
    }

    /** Builds the ViewModel and waits for init's TokenStore read, which runs
     *  on DataStore's own thread. Without the wait that read could land after
     *  a test typed a URL and overwrite it. */
    private fun newViewModel(
        fake: FakeSvcsApi,
        /** Records every (url, token) a client was built with. */
        built: MutableList<Pair<String, String>>? = null,
        /** Records every (url, token, fingerprint) a pinned client was built with. */
        pinned: MutableList<Triple<String, String, String>>? = null,
    ): ServerSettingsViewModel {
        val app = RuntimeEnvironment.getApplication()
        val vm = ServerSettingsViewModel(
            app,
            apiFactory = { url, tok -> built?.add(url to tok); fake },
            pinnedApiFactory = { url, tok, fp -> pinned?.add(Triple(url, tok, fp)); fake },
            ioDispatcher = testDispatcher,
            tokenCipher = InMemoryCipher,
        )
        drainUntil { vm.state.value.settingsLoaded }
        return vm
    }

    /** Runs the test dispatcher until [done] (bounded by real time, since the
     *  DataStore work it waits on happens on another thread). */
    private fun drainUntil(done: () -> Boolean) {
        val deadline = System.nanoTime() + 5_000_000_000L
        while (!done() && System.nanoTime() < deadline) {
            testDispatcher.scheduler.runCurrent()
            Thread.sleep(5)
        }
        testDispatcher.scheduler.runCurrent()
    }

    @Test
    fun `successful probe reports connected and stores capabilities`() = runTest {
        val fake = FakeSvcsApi().apply {
            probeResult = ProbeResult.Ok(Capabilities(app = "SVCS", editionLabel = "Field Edition"))
        }
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()  // let init's TokenStore read settle

        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.onTokenChanged("secret-token")
        vm.testConnection()
        testDispatcher.scheduler.runCurrent()

        val s = vm.state.value
        assertTrue(s.ok)
        assertEquals("Connected to Field Edition.", s.message)
        assertEquals("http://192.168.1.42:5000", s.serverUrl)
        assertEquals(1, fake.probeCount)
    }

    @Test
    fun `bad credential surfaces a re-create-token message`() = runTest {
        val fake = FakeSvcsApi().apply { probeResult = ProbeResult.BadCredential }
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()

        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.onTokenChanged("wrong-token")
        vm.testConnection()
        testDispatcher.scheduler.runCurrent()

        val s = vm.state.value
        assertEquals(false, s.ok)
        assertTrue(s.message!!.contains("rejected that token"))
    }

    @Test
    fun `an unreachable server reports the detail`() = runTest {
        val fake = FakeSvcsApi().apply {
            probeResult = ProbeResult.Unreachable("connection refused")
        }
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()

        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.testConnection()
        testDispatcher.scheduler.runCurrent()

        assertTrue(vm.state.value.message!!.contains("connection refused"))
        assertEquals(false, vm.state.value.ok)
    }

    @Test
    fun `a public address needs explicit consent before probing`() = runTest {
        val fake = FakeSvcsApi()
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()

        vm.onServerUrlChanged("8.8.8.8:5000")
        vm.testConnection()
        testDispatcher.scheduler.runCurrent()

        assertTrue(vm.state.value.needsPublicConsent)
        assertEquals(0, fake.probeCount)

        vm.confirmPublicAddress()
        testDispatcher.scheduler.runCurrent()
        assertEquals(1, fake.probeCount)
    }

    @Test
    fun `a private address never needs consent`() = runTest {
        val fake = FakeSvcsApi()
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()

        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.testConnection()
        testDispatcher.scheduler.runCurrent()

        assertEquals(false, vm.state.value.needsPublicConsent)
        assertEquals(1, fake.probeCount)
    }

    // save() and savePushConfig() below go through TokenStore's real DataStore
    // write path (Robolectric provides a real, if synthetic, filesystem for it).
    // That write runs on DataStore's own internal dispatcher, not testDispatcher,
    // so a single runCurrent() raced it and these two tests failed now and then.
    // awaitSaved() keeps draining the test dispatcher (bounded, real time) until
    // the continuation after the write has run.

    private fun ServerSettingsViewModel.awaitSaved(count: Int = 1) =
        drainUntil { state.value.saveCount >= count }

    @Test
    fun `save persists then reloads push config through the paired api`() = runTest {
        val fake = FakeSvcsApi()
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()

        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.onTokenChanged("secret-token")
        vm.save()
        vm.awaitSaved()

        assertEquals(1, vm.state.value.saveCount)
        assertTrue(vm.state.value.ok)
        assertTrue(vm.state.value.pushLoaded)
    }

    @Test
    fun `savePushConfig sends the edited fields through the paired api`() = runTest {
        val fake = FakeSvcsApi()
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()

        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.onTokenChanged("secret-token")
        vm.save()
        vm.awaitSaved()

        vm.togglePushEnabled()
        vm.onPushTopicChanged("https://ntfy.sh/my-topic")
        vm.savePushConfig()
        testDispatcher.scheduler.runCurrent()

        assertEquals(1, fake.savePushConfigCalls.size)
        val call = fake.savePushConfigCalls.first()
        assertEquals(true, call.enabled)
        assertEquals("https://ntfy.sh/my-topic", call.topicUrl)
        assertTrue(vm.state.value.pushOk)
    }

    @Test
    fun `no saved pairing means push actions are inert`() = runTest {
        val fake = FakeSvcsApi()
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()

        // Never called save(), so serverUrl/token are still blank.
        vm.loadPushConfig()
        testDispatcher.scheduler.runCurrent()

        assertEquals(false, vm.state.value.pushLoaded)
        assertEquals(0, fake.savePushConfigCalls.size)
    }

    // ── 7.4: how a cancelled or unsaved re-pair behaves ──────────────────

    @Test
    fun `push actions use the saved pairing, never an unsaved draft`() = runTest {
        val fake = FakeSvcsApi()
        val built = mutableListOf<Pair<String, String>>()
        val vm = newViewModel(fake, built)
        testDispatcher.scheduler.runCurrent()

        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.onTokenChanged("secret-token")
        vm.save()
        vm.awaitSaved()
        built.clear()

        // A re-pair the user starts and never saves.
        vm.onServerUrlChanged("10.9.9.9:5000")
        vm.onTokenChanged("draft-token")
        vm.onPushTopicChanged("https://ntfy.sh/my-topic")
        vm.savePushConfig()
        vm.testPush()
        vm.loadPushConfig()
        testDispatcher.scheduler.runCurrent()

        assertTrue(built.isNotEmpty())
        assertTrue(built.all { it == ("http://192.168.1.42:5000" to "secret-token") })
    }

    @Test
    fun `an unsaved draft alone does not enable push actions`() = runTest {
        val fake = FakeSvcsApi()
        val built = mutableListOf<Pair<String, String>>()
        val vm = newViewModel(fake, built)
        testDispatcher.scheduler.runCurrent()

        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.onTokenChanged("draft-token")
        vm.loadPushConfig()
        vm.savePushConfig()
        testDispatcher.scheduler.runCurrent()

        assertEquals(0, built.size)
        assertEquals(false, vm.state.value.pushLoaded)
    }

    @Test
    fun `editing the url or token clears the connected state`() = runTest {
        val fake = FakeSvcsApi()
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.onTokenChanged("secret-token")
        vm.save()
        vm.awaitSaved()
        assertTrue(vm.state.value.ok)

        vm.onTokenChanged("another-token")
        assertEquals(false, vm.state.value.ok)

        vm.save()
        vm.awaitSaved(2)
        assertTrue(vm.state.value.ok)
        vm.onServerUrlChanged("192.168.1.43:5000")
        assertEquals(false, vm.state.value.ok)
    }

    @Test
    fun `discardChanges restores the saved pairing and writes nothing`() = runTest {
        val fake = FakeSvcsApi()
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.onTokenChanged("secret-token")
        vm.save()
        vm.awaitSaved()

        vm.onServerUrlChanged("10.9.9.9:5000")
        vm.onTokenChanged("draft-token")
        vm.discardChanges()

        assertEquals("192.168.1.42:5000", vm.state.value.serverUrl)
        assertEquals("secret-token", vm.state.value.token)
        assertEquals(null, vm.state.value.capabilities)
        assertEquals(1, vm.state.value.saveCount)
    }

    @Test
    fun `save marks the view model busy until the write finishes`() = runTest {
        val fake = FakeSvcsApi()
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.onTokenChanged("secret-token")

        vm.save()
        // The screen disables DISCARD CHANGES while busy, so a discard cannot
        // race a write that is still in flight.
        assertTrue(vm.state.value.busy)

        vm.awaitSaved()
        assertEquals(false, vm.state.value.busy)
        assertEquals("secret-token", vm.state.value.savedToken)
    }

    // ── Certificate pinning: the pairing's trust anchor (S24-002, S25-024) ──

    private val goodFp = "ab".repeat(32)

    @Test
    fun `a scanned pairing code with a fingerprint fills the draft and resets consent`() = runTest {
        val vm = newViewModel(FakeSvcsApi())
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("8.8.8.8:5000")
        vm.testConnection()
        testDispatcher.scheduler.runCurrent()
        assertTrue(vm.state.value.needsPublicConsent)

        val ok = vm.applyPairingCode("svcs://pair?u=https%3A%2F%2F192.168.1.42%3A5443&t=tok&fp=$goodFp")

        assertTrue(ok)
        val s = vm.state.value
        assertEquals("https://192.168.1.42:5443", s.serverUrl)
        assertEquals("tok", s.token)
        assertEquals(goodFp, s.fingerprint)
        assertEquals(false, s.needsPublicConsent)
        assertEquals(false, s.ok)
    }

    @Test
    fun `a pairing code without a fingerprint clears an old one`() = runTest {
        val vm = newViewModel(FakeSvcsApi())
        testDispatcher.scheduler.runCurrent()
        vm.onFingerprintChanged(goodFp)

        assertTrue(vm.applyPairingCode("svcs://pair?u=http%3A%2F%2F192.168.1.42%3A5000&t=tok"))

        assertEquals("", vm.state.value.fingerprint)
    }

    @Test
    fun `text that is not a pairing code is refused and changes nothing`() = runTest {
        val vm = newViewModel(FakeSvcsApi())
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("192.168.1.42")

        assertEquals(false, vm.applyPairingCode("https://example.com"))
        assertEquals("192.168.1.42", vm.state.value.serverUrl)
    }

    @Test
    fun `save with a fingerprint stores it and the pinned client is used afterwards`() = runTest {
        val pinned = mutableListOf<Triple<String, String, String>>()
        val vm = newViewModel(FakeSvcsApi(), pinned = pinned)
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("https://192.168.1.42:5443")
        vm.onTokenChanged("secret-token")
        vm.onFingerprintChanged(goodFp.uppercase().chunked(2).joinToString(":"))

        vm.save()
        vm.awaitSaved()

        assertEquals(goodFp, vm.state.value.savedFingerprint)
        runBlocking {
            val store = TokenStore(RuntimeEnvironment.getApplication(), InMemoryCipher)
            assertEquals(goodFp, store.fingerprint())
        }
        assertTrue(pinned.isNotEmpty())
        assertEquals(goodFp, pinned.last().third)
    }

    @Test
    fun `testing a connection builds a pinned client when a fingerprint is set`() = runTest {
        val pinned = mutableListOf<Triple<String, String, String>>()
        val built = mutableListOf<Pair<String, String>>()
        val vm = newViewModel(FakeSvcsApi(), built = built, pinned = pinned)
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("https://192.168.1.42:5443")
        vm.onTokenChanged("tok")
        vm.onFingerprintChanged(goodFp)

        vm.testConnection()
        testDispatcher.scheduler.runCurrent()

        assertEquals(listOf(Triple("https://192.168.1.42:5443", "tok", goodFp)), pinned)
        assertTrue(built.isEmpty())
    }

    @Test
    fun `a probe result is dropped when the fingerprint changes mid flight`() = runTest {
        val fake = FakeSvcsApi().apply {
            probeResult = ProbeResult.Ok(Capabilities(app = "SVCS", editionLabel = "Field Edition"))
        }
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("https://192.168.1.42:5443")
        vm.onTokenChanged("tok")
        vm.onFingerprintChanged(goodFp)

        vm.testConnection()
        vm.onFingerprintChanged(goodFp.reversed())
        testDispatcher.scheduler.runCurrent()

        assertEquals(false, vm.state.value.ok)
        assertEquals(null, vm.state.value.capabilities)
    }

    @Test
    fun `editing the fingerprint clears the connected state`() = runTest {
        val fake = FakeSvcsApi().apply {
            probeResult = ProbeResult.Ok(Capabilities(app = "SVCS", editionLabel = "Field Edition"))
        }
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.onTokenChanged("tok")
        vm.testConnection()
        testDispatcher.scheduler.runCurrent()
        assertTrue(vm.state.value.ok)

        vm.onFingerprintChanged(goodFp)

        assertEquals(false, vm.state.value.ok)
        assertEquals(null, vm.state.value.capabilities)
    }

    @Test
    fun `a malformed fingerprint blocks the test and says why`() = runTest {
        val fake = FakeSvcsApi()
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("https://192.168.1.42:5443")
        vm.onTokenChanged("tok")
        vm.onFingerprintChanged("abc123")

        vm.testConnection()
        testDispatcher.scheduler.runCurrent()

        assertTrue(vm.state.value.fingerprintError!!.contains("64 hex"))
        assertEquals(0, fake.probeCount)
        assertEquals(false, vm.state.value.ok)
    }

    @Test
    fun `a malformed fingerprint blocks save and nothing is written`() = runTest {
        val vm = newViewModel(FakeSvcsApi())
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("https://192.168.1.42:5443")
        vm.onTokenChanged("tok")
        vm.onFingerprintChanged("not a fingerprint")

        vm.save()
        testDispatcher.scheduler.runCurrent()
        Thread.sleep(50)
        testDispatcher.scheduler.runCurrent()

        assertTrue(vm.state.value.fingerprintError != null)
        assertEquals(0, vm.state.value.saveCount)
        assertEquals(false, vm.state.value.busy)
        runBlocking {
            assertEquals(null, TokenStore(RuntimeEnvironment.getApplication(), InMemoryCipher).token())
        }
    }

    @Test
    fun `a fingerprint with a plain http address is refused`() = runTest {
        val fake = FakeSvcsApi()
        val vm = newViewModel(fake)
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("192.168.1.42:5000")
        vm.onTokenChanged("tok")
        vm.onFingerprintChanged(goodFp)

        vm.testConnection()
        testDispatcher.scheduler.runCurrent()

        assertTrue(vm.state.value.fingerprintError!!.contains("https://"))
        assertEquals(0, fake.probeCount)
    }

    @Test
    fun `typing again removes the fingerprint error`() = runTest {
        val vm = newViewModel(FakeSvcsApi())
        testDispatcher.scheduler.runCurrent()
        vm.onServerUrlChanged("https://192.168.1.42:5443")
        vm.onTokenChanged("tok")
        vm.onFingerprintChanged("bad")
        vm.testConnection()
        assertTrue(vm.state.value.fingerprintError != null)

        vm.onFingerprintChanged(goodFp)

        assertEquals(null, vm.state.value.fingerprintError)
    }

    @Test
    fun `fingerprintProblem accepts blank and valid values only with https`() {
        assertEquals(null, fingerprintProblem("http://192.168.1.42:5000", ""))
        assertEquals(null, fingerprintProblem("https://192.168.1.42:5443", goodFp))
        assertTrue(fingerprintProblem("https://192.168.1.42:5443", "zz".repeat(32)) != null)
        assertTrue(fingerprintProblem("http://192.168.1.42:5000", goodFp) != null)
    }

    @Test
    fun `normalizeUrl handles the shapes a person types`() = runTest {
        val vm = newViewModel(FakeSvcsApi())
        assertEquals("http://192.168.1.42:5000", vm.normalizeUrl("192.168.1.42"))
        assertEquals("http://192.168.1.42:8000", vm.normalizeUrl("192.168.1.42:8000/"))
        assertEquals("https://nas.local:5443", vm.normalizeUrl("https://nas.local:5443"))
        assertEquals("http://[fe80::1]:5000", vm.normalizeUrl("http://[fe80::1]"))
        assertEquals("http://192.168.1.42:5000", vm.normalizeUrl("http://user:pw@192.168.1.42"))
        assertEquals(null, vm.normalizeUrl("   "))
        assertEquals(null, vm.normalizeUrl("http://[bad"))
        assertEquals(null, vm.normalizeUrl("ht tp://bad host"))
    }
}
