package org.svcs.mobile.ui

import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.withContext
import org.svcs.mobile.net.Fetched
import org.svcs.mobile.net.SvcsApiClient

/** What the shell's notification poll remembers between rounds. */
internal class ShellPollState {
    var lastJob: Double? = null
    var jobBaselined = false
    var lastEvent: String? = null
    var eventBaselined = false
}

internal enum class PollStep { Continue, Unauthorized }

/**
 * One round of the shell's notification poll. The first result of each feed
 * only baselines (finished before the app opened is history, not news).
 *
 * A rejected token ends the round at once: the server locks an IP out after
 * 10 failed auths in 300 s, and a revoked token would otherwise trip that in
 * under a minute and rate limit the re-pair probe too.
 */
internal suspend fun pollShellOnce(
    client: SvcsApiClient,
    state: ShellPollState,
    io: CoroutineDispatcher,
    notifyJob: (label: String, status: String, kind: String) -> Unit,
    notifyEvent: (headline: String) -> Unit,
): PollStep {
    val jobs = withContext(io) { client.jobsRecent(1) }
    if (jobs == Fetched.Unauthorized) return PollStep.Unauthorized
    if (jobs is Fetched.Ok) {
        val newest = jobs.value.jobs.firstOrNull()
        val ts = newest?.endedAt
        if (!state.jobBaselined) {
            state.lastJob = ts
            state.jobBaselined = true
        } else if (newest != null && ts != null && ts != state.lastJob) {
            state.lastJob = ts
            notifyJob(newest.label, newest.status, newest.kind)
        }
    }
    val events = withContext(io) { client.eventsRecent(1) }
    if (events == Fetched.Unauthorized) return PollStep.Unauthorized
    if (events is Fetched.Ok) {
        val ev = events.value.events.firstOrNull()
        val et = ev?.wallTime
        if (!state.eventBaselined) {
            state.lastEvent = et
            state.eventBaselined = true
        } else if (ev != null && et != null && et != state.lastEvent) {
            state.lastEvent = et
            notifyEvent(ev.headline())
        }
    }
    return PollStep.Continue
}
