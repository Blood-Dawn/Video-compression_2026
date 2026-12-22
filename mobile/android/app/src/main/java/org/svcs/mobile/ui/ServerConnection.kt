package org.svcs.mobile.ui

import org.svcs.mobile.net.PinnedTls
import org.svcs.mobile.net.ProbeResult

/**
 * Why a saved pairing could not be used just now. The pairing stays saved;
 * this only drives the banner and whether the app keeps retrying.
 *
 * [needsRepair] is true when retrying cannot help (the token was revoked,
 * the certificate changed, the address is not an SVCS server) and the user
 * has to fix the pairing in MORE.
 */
data class ServerProblem(val message: String, val needsRepair: Boolean)

fun serverProblemFor(probe: ProbeResult): ServerProblem? = when (probe) {
    is ProbeResult.Ok -> null
    ProbeResult.BadCredential -> ServerProblem(
        "Your server no longer accepts this phone's pairing. Pair it again in MORE.", needsRepair = true)
    is ProbeResult.RateLimited -> ServerProblem(
        "Your server asked this phone to slow down. Trying again shortly.", needsRepair = false)
    is ProbeResult.NotSvcs -> ServerProblem(
        "The saved server address answered, but not like an SVCS server. Check it in MORE.", needsRepair = true)
    is ProbeResult.Unreachable ->
        if (probe.detail.contains(PinnedTls.PIN_MISMATCH_DETAIL)) {
            ServerProblem(
                "Your server's certificate changed since this phone was paired. Pair again in MORE.",
                needsRepair = true)
        } else {
            ServerProblem(
                "Your paired server is not reachable right now. It may be asleep, or this phone is " +
                    "off its network. Trying again.",
                needsRepair = false)
        }
}

/** Seconds before automatic retry number [attempt] (0 based): 15, 30, 60,
 *  120, 240, then every 5 minutes, or what the server asked for if longer. */
fun retryDelaySeconds(attempt: Int, retryAfterSeconds: Int? = null): Long {
    val backoff = (15L shl attempt.coerceIn(0, 5)).coerceAtMost(300L)
    return maxOf(backoff, (retryAfterSeconds ?: 0).toLong())
}
