package org.svcs.mobile.update

import java.io.File
import java.net.URI
import java.security.MessageDigest

/**
 * The checks that stand between a GitHub release and the package installer.
 * Pure JVM (no Android types), so every rule is unit tested.
 *
 *  - Both the APK and SHA256SUMS.txt must come over https from GitHub's own
 *    hosts. A hostile JSON value or a redirect cannot point the download at
 *    plain http or another server.
 *  - The asset name becomes a file name, so it must be a plain *.apk name.
 *  - The downloaded file is kept only when its SHA-256 matches.
 *  - Before the installer opens, the APK must be signed by the same key as
 *    the running app. The checksum comes from the same release as the APK,
 *    so it only proves the download is intact; the signer proves who built it.
 *
 * Author: Bloodawn (KheivenD), 2026-12-19 (cleanup review S24-029, S25-029).
 */
object UpdateSafety {

    /** github.com serves the release link and redirects to one of the others. */
    val ALLOWED_HOSTS = setOf(
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    )

    private val ASSET_NAME = Regex("^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

    fun isAllowedUrl(url: String?): Boolean {
        if (url.isNullOrBlank()) return false
        val uri = try { URI(url) } catch (e: Exception) { return false }
        if (!"https".equals(uri.scheme, ignoreCase = true)) return false
        if (uri.rawUserInfo != null) return false
        if (uri.port != -1 && uri.port != 443) return false
        val host = uri.host?.lowercase()?.trimEnd('.') ?: return false
        return host in ALLOWED_HOSTS
    }

    fun isSafeAssetName(name: String?): Boolean =
        name != null && ASSET_NAME.matches(name) && !name.contains("..") &&
            name.endsWith(".apk", ignoreCase = true)

    enum class Verdict { OK, NO_CHECKSUM, MISMATCH }

    /** Checks [file] against [expectedSha256]; deletes it unless the hash matches. */
    fun verifyAndKeep(file: File, expectedSha256: String?): Verdict {
        val verdict = when {
            expectedSha256.isNullOrBlank() -> Verdict.NO_CHECKSUM
            !sha256Hex(file).equals(expectedSha256.trim(), ignoreCase = true) -> Verdict.MISMATCH
            else -> Verdict.OK
        }
        if (verdict != Verdict.OK) file.delete()
        return verdict
    }

    /**
     * True when the APK is signed by the key the installed app uses now.
     * [apkSigners] may include older keys from a rotation history; every
     * current signer of the installed app must be among them. Empty sets
     * (unsigned APK, unreadable package info) are refused.
     */
    fun sameSigner(installedCurrent: Set<String>, apkSigners: Set<String>): Boolean =
        installedCurrent.isNotEmpty() && apkSigners.isNotEmpty() &&
            apkSigners.containsAll(installedCurrent)

    fun sha256Hex(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buf = ByteArray(64 * 1024)
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                digest.update(buf, 0, n)
            }
        }
        return hex(digest.digest())
    }

    fun sha256Hex(bytes: ByteArray): String =
        hex(MessageDigest.getInstance("SHA-256").digest(bytes))

    private fun hex(b: ByteArray): String = b.joinToString("") { "%02x".format(it) }
}
