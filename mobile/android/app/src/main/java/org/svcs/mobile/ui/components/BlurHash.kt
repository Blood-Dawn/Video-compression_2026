package org.svcs.mobile.ui.components

import android.graphics.Bitmap
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sign

/**
 * BlurHash decoder (https://blurha.sh): turns the short string the server sends
 * with each clip into a tiny blurred picture, shown until the thumbnail lands.
 *
 * Author: Bloodawn (KheivenD), 2026-12-26.
 */
object BlurHash {
    private const val ALPHABET =
        "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz#\$%*+,-.:;=?@[]^_{|}~"

    private fun d83(s: String): Int = s.fold(0) { v, c -> v * 83 + ALPHABET.indexOf(c) }

    private fun toLinear(v: Int): Double {
        val x = v / 255.0
        return if (x <= 0.04045) x / 12.92 else ((x + 0.055) / 1.055).pow(2.4)
    }

    private fun toSrgb(v: Double): Int {
        val x = v.coerceIn(0.0, 1.0)
        val s = if (x <= 0.0031308) x * 12.92 else 1.055 * x.pow(1 / 2.4) - 0.055
        return (s * 255).roundToInt()
    }

    /** ARGB pixels, or null when [hash] is not a BlurHash. */
    fun decode(hash: String, width: Int = 32, height: Int = 18): IntArray? {
        if (hash.length < 6 || hash.any { it !in ALPHABET }) return null
        val size = d83(hash.substring(0, 1))
        val nx = size % 9 + 1
        val ny = size / 9 + 1
        if (hash.length != 4 + 2 * nx * ny) return null
        val peak = (d83(hash.substring(1, 2)) + 1) / 166.0
        val dc = d83(hash.substring(2, 6))
        val colors = ArrayList<DoubleArray>(nx * ny)
        colors.add(doubleArrayOf(toLinear(dc shr 16 and 255), toLinear(dc shr 8 and 255), toLinear(dc and 255)))
        for (i in 1 until nx * ny) {
            val v = d83(hash.substring(4 + i * 2, 6 + i * 2))
            colors.add(intArrayOf(v / 361, v / 19 % 19, v % 19).map { q ->
                val s = (q - 9) / 9.0
                sign(s) * s * s * peak
            }.toDoubleArray())
        }
        return IntArray(width * height) { p ->
            val x = p % width
            val y = p / width
            val rgb = DoubleArray(3)
            for (j in 0 until ny) {
                for (i in 0 until nx) {
                    val basis = cos(PI * x * i / width) * cos(PI * y * j / height)
                    val c = colors[i + j * nx]
                    for (k in 0..2) rgb[k] += c[k] * basis
                }
            }
            (0xFF shl 24) or (toSrgb(rgb[0]) shl 16) or (toSrgb(rgb[1]) shl 8) or toSrgb(rgb[2])
        }
    }

    fun bitmap(hash: String, width: Int = 32, height: Int = 18): Bitmap? =
        decode(hash, width, height)?.let { Bitmap.createBitmap(it, width, height, Bitmap.Config.ARGB_8888) }
}
