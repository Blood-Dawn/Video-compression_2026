package org.svcs.mobile.ui.server.settings

import com.google.zxing.BarcodeFormat
import com.google.zxing.DecodeHintType
import com.google.zxing.MultiFormatReader
import com.google.zxing.qrcode.QRCodeWriter
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import org.svcs.mobile.net.PairingCode

/**
 * The in-app scanner decodes the dashboard's pairing QR from a camera-style
 * luminance buffer, including rows padded past the image width, and the
 * decoded text parses as a pairing code.
 */
class PairingQrDecodeTest {

    private val payload = "svcs://pair?u=http%3A%2F%2F192.168.1.42%3A5000&t=svcs_abc123"

    private fun reader() = MultiFormatReader().apply {
        setHints(mapOf(DecodeHintType.POSSIBLE_FORMATS to listOf(BarcodeFormat.QR_CODE)))
    }

    /** Render [text] as a QR into a white luminance frame with [pad] spare bytes per row. */
    private fun frame(text: String, size: Int, pad: Int, dropLastPad: Boolean): ByteArray {
        val matrix = QRCodeWriter().encode(text, BarcodeFormat.QR_CODE, size, size)
        val stride = size + pad
        val out = ByteArray(stride * size) { 0xFF.toByte() }
        for (y in 0 until size) for (x in 0 until size) {
            if (matrix.get(x, y)) out[y * stride + x] = 0
        }
        return if (dropLastPad) out.copyOf(stride * size - pad) else out
    }

    @Test
    fun decodesUnpaddedFrame() {
        val text = decodeLuma(reader(), frame(payload, 300, 0, false), 300, 300, 300)
        assertEquals(payload, text)
        assertNotNull(PairingCode.parse(text!!))
    }

    @Test
    fun decodesPaddedRowsWithShortLastRow() {
        val text = decodeLuma(reader(), frame(payload, 300, 64, true), 364, 300, 300)
        assertEquals(payload, text)
    }

    @Test
    fun blankFrameIsNull() {
        val blank = ByteArray(200 * 200) { 0xFF.toByte() }
        assertNull(decodeLuma(reader(), blank, 200, 200, 200))
    }

    @Test
    fun halfTypedCodeIsNotACrash() {
        assertNull(PairingCode.parse("svcs://pair?u=http%3"))
        assertNull(PairingCode.parse("svcs://pair?u=http%3A%2F%2Fx&t=ab%"))
    }
}
