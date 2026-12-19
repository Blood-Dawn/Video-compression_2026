package org.svcs.mobile.update

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * The gate between a GitHub release and the package installer
 * (cleanup review S24-029, S25-029): where the APK may come from, what it
 * may be named, the checksum step, and the signer comparison.
 */
class UpdateSafetyTest {

    @Test
    fun onlyHttpsGitHubUrlsAreAllowed() {
        assertTrue(UpdateSafety.isAllowedUrl(
            "https://github.com/Blood-Dawn/Video-compression_2026/releases/download/v1/svcs.apk"))
        assertTrue(UpdateSafety.isAllowedUrl("https://objects.githubusercontent.com/x/svcs.apk"))
        assertTrue(UpdateSafety.isAllowedUrl("https://release-assets.githubusercontent.com/x"))
        assertFalse(UpdateSafety.isAllowedUrl("http://github.com/x/svcs.apk"))
        assertFalse(UpdateSafety.isAllowedUrl("https://github.com.evil.example/svcs.apk"))
        assertFalse(UpdateSafety.isAllowedUrl("https://evil.example/svcs.apk"))
        assertFalse(UpdateSafety.isAllowedUrl("https://user:pw@github.com/svcs.apk"))
        assertFalse(UpdateSafety.isAllowedUrl("https://github.com:8443/svcs.apk"))
        assertFalse(UpdateSafety.isAllowedUrl("file:///sdcard/svcs.apk"))
        assertFalse(UpdateSafety.isAllowedUrl(null))
        assertFalse(UpdateSafety.isAllowedUrl("not a url"))
    }

    @Test
    fun assetNameMustBeAPlainApkName() {
        assertTrue(UpdateSafety.isSafeAssetName("svcs-1.4.0-universal.apk"))
        assertFalse(UpdateSafety.isSafeAssetName("../../shared_prefs/x.apk"))
        assertFalse(UpdateSafety.isSafeAssetName("a/b.apk"))
        assertFalse(UpdateSafety.isSafeAssetName(".hidden.apk"))
        assertFalse(UpdateSafety.isSafeAssetName("svcs..apk"))
        assertFalse(UpdateSafety.isSafeAssetName("svcs.zip"))
        assertFalse(UpdateSafety.isSafeAssetName(""))
        assertFalse(UpdateSafety.isSafeAssetName(null))
    }

    private fun tempApk(bytes: ByteArray): File =
        File.createTempFile("update", ".apk").apply { writeBytes(bytes); deleteOnExit() }

    @Test
    fun missingChecksumDiscardsTheDownload() {
        val f = tempApk(byteArrayOf(1, 2, 3))
        assertEquals(UpdateSafety.Verdict.NO_CHECKSUM, UpdateSafety.verifyAndKeep(f, null))
        assertFalse(f.exists())
    }

    @Test
    fun wrongChecksumDiscardsTheDownload() {
        val f = tempApk(byteArrayOf(1, 2, 3))
        assertEquals(UpdateSafety.Verdict.MISMATCH, UpdateSafety.verifyAndKeep(f, "0".repeat(64)))
        assertFalse(f.exists())
    }

    @Test
    fun matchingChecksumKeepsTheDownload() {
        val bytes = "apk bytes".toByteArray()
        val f = tempApk(bytes)
        val sha = UpdateSafety.sha256Hex(bytes)
        assertEquals(UpdateSafety.Verdict.OK, UpdateSafety.verifyAndKeep(f, sha.uppercase()))
        assertTrue(f.exists())
        f.delete()
    }

    @Test
    fun signerMustMatchTheInstalledApp() {
        val ours = setOf("aa")
        assertTrue(UpdateSafety.sameSigner(ours, setOf("aa")))
        // A rotated key keeps the old one in the APK's history.
        assertTrue(UpdateSafety.sameSigner(ours, setOf("aa", "bb")))
        assertFalse(UpdateSafety.sameSigner(ours, setOf("bb")))
        assertFalse(UpdateSafety.sameSigner(ours, emptySet()))
        assertFalse(UpdateSafety.sameSigner(emptySet(), setOf("aa")))
    }
}
