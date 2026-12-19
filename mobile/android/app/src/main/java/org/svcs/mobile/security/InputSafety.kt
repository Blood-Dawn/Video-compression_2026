package org.svcs.mobile.security

/**
 * Small pure checks on input that comes from outside the app, kept free of
 * Android types so they run in plain JVM tests.
 */
object InputSafety {

    /**
     * True when a URI shared in through ACTION_SEND may be opened.
     *
     * Only content:// from another app's provider. A file:// URI, or one that
     * names this app's own FileProvider, would make the compressor read SVCS's
     * private files (a decrypted clip) with the app's own identity and copy
     * them to the public Movies folder.
     */
    fun isAcceptableSharedUri(scheme: String?, authority: String?, ownAuthorities: Set<String>): Boolean {
        if (!scheme.equals("content", ignoreCase = true)) return false
        val auth = authority?.trim().orEmpty()
        if (auth.isEmpty()) return false
        return ownAuthorities.none { it.equals(auth, ignoreCase = true) }
    }

    private val USERINFO = Regex("""^([A-Za-z][A-Za-z0-9+.-]*://)[^/?#]*@""")

    /**
     * A camera address safe to draw on screen: the user name and password
     * between "://" and "@" are removed. Everything else is kept.
     */
    fun redactCameraUrl(url: String): String = USERINFO.replace(url.trim(), "$1")
}
