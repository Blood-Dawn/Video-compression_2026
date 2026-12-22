package org.svcs.mobile.data

/**
 * Round-trips tokens without AndroidKeyStore, which Robolectric lacks. The
 * real AES-GCM path is covered on a device by TokenStorePersistenceTest.
 */
object InMemoryCipher : TokenCipher {
    override fun encrypt(plain: String) = "test:" + plain
    override fun decrypt(blob: String): String {
        require(blob.startsWith("test:")) { "not written by this cipher" }
        return blob.removePrefix("test:")
    }
}
