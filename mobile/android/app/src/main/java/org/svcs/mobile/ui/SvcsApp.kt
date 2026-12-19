package org.svcs.mobile.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBarItemDefaults
import org.svcs.mobile.ui.components.SvcsIcons
import org.svcs.mobile.ui.theme.SvcsAmber
import org.svcs.mobile.ui.theme.SvcsAmberContainer
import org.svcs.mobile.ui.theme.SvcsBorder
import org.svcs.mobile.ui.theme.SvcsSurface
import org.svcs.mobile.ui.theme.SvcsTextDim
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.material3.TextButton
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import org.svcs.mobile.ui.theme.SvcsOrange
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.svcs.mobile.JobNotifier
import org.svcs.mobile.data.TokenStore
import org.svcs.mobile.net.Capabilities
import org.svcs.mobile.net.Fetched
import org.svcs.mobile.net.ProbeResult
import org.svcs.mobile.net.SvcsApi
import org.svcs.mobile.net.SvcsApiClient
import org.svcs.mobile.ui.compress.CompressScreen
import org.svcs.mobile.ui.compress.CompressViewModel
import org.svcs.mobile.ui.saved.CompressLibraryScreen
import org.svcs.mobile.ui.server.ServerScreen
import org.svcs.mobile.ui.server.ServerTab
import org.svcs.mobile.ui.server.settings.ServerSettingsScreen

/**
 * Bottom-bar tabs. Since 2026-09-24 the five Server Mode sections (HOME,
 * LIBRARY, LIVE, EVENTS, METRICS) live under SERVER as top tabs
 * (server/ServerScreen.kt), so the bar is at most four items instead of eight.
 */
enum class Tab(val label: String, val icon: androidx.compose.ui.graphics.vector.ImageVector) {
    // Fall roadmap Phase 1: the standalone, server-free compressor. Always
    // visible and the default landing tab - unlike every tab below it, it
    // needs no paired desktop and no network at all. See
    // STANDALONE-COMPRESSOR-ROADMAP.md section 3: everything below COMPRESS
    // is "Server Mode", a secondary feature now rather than the whole app.
    COMPRESS("COMPRESS", SvcsIcons.Compress),
    // Fall roadmap Phase 1.5: local library of on-device compression jobs.
    // Always visible alongside COMPRESS for the same reason - no pairing,
    // no network. Distinct from Server Mode's LIBRARY, which is the server's
    // remote catalog.
    SAVED("SAVED", SvcsIcons.Saved),
    // Server Mode, only once a server is paired.
    SERVER("SERVER", SvcsIcons.Server),
    MORE("MORE", SvcsIcons.More),
}

/**
 * App shell (M2).
 *
 * Pairing state decides what renders: with no stored token there is nothing to
 * show but the pairing screen, so the bottom nav does not appear at all rather
 * than offering four tabs that would each report "not paired".
 *
 * 2026-08-16 rework (0.3.1): a re-pair no longer tears the whole UI down.
 * Previously every save nulled `api` and dropped to the splash while the probe
 * re-ran, and combined with the stale save-event replay in the settings screen
 * (see ServerSettingsScreen) the shell cycled splash <-> settings forever the
 * moment the user opened MORE after pairing; on the device it read as "the
 * screen is glitching". Now the old session keeps rendering while the new
 * probe runs, and a successful (re)pair lands the user on HOME, which is also
 * the explicit "you are in the app now" moment the pairing flow was missing.
 *
 * Author: Bloodawn (KheivenD), 2026-07-19 (M2); reworked 2026-08-16.
 */
@Composable
fun SvcsApp(
    sharedVideo: android.net.Uri? = null,
    onSharedVideoConsumed: () -> Unit = {},
) {
    val context = LocalContext.current
    val store = remember { TokenStore(context) }

    var api by remember { mutableStateOf<SvcsApiClient?>(null) }
    var caps by remember { mutableStateOf<Capabilities?>(null) }
    var checked by remember { mutableStateOf(false) }
    var tab by remember { mutableStateOf(Tab.COMPRESS) }
    var serverTab by remember { mutableStateOf(ServerTab.HOME) }

    /**
     * Bumped whenever credentials are saved (a real save, not a replay; the
     * settings screen guarantees that since 0.3.1). Keying both the pairing
     * probe and the per-tab ViewModels on this is what makes re-pairing take
     * effect without a force-quit.
     */
    var sessionEpoch by remember { mutableStateOf(0) }

    // Why the saved pairing could not be used, if it could not. The pairing
    // itself stays saved: a probe that fails at launch (server asleep, phone
    // off its network) is retried instead of silently becoming "unpaired".
    var serverProblem by remember { mutableStateOf<ServerProblem?>(null) }
    var probeAttempt by remember { mutableStateOf(0) }
    var autoRetries by remember { mutableStateOf(0) }
    var retryAfterSeconds by remember { mutableStateOf<Int?>(null) }
    var probedEpoch by remember { mutableStateOf(-1) }

    // Same key as the COMPRESS tab below, so this is the same instance: a
    // video shared in from another app lands there even before the pairing
    // probe finishes.
    val compressVm: CompressViewModel = viewModel(key = "compress")
    LaunchedEffect(sharedVideo) {
        if (sharedVideo != null) {
            compressVm.onVideoPicked(sharedVideo)
            tab = Tab.COMPRESS
            onSharedVideoConsumed()
        }
    }

    // Restore the saved pairing and ask the server what it can do. Re-runs on
    // re-pair so the new token is picked up in place. The previous session
    // stays on screen while this runs; only the RESULT swaps the UI.
    LaunchedEffect(sessionEpoch, probeAttempt) {
        // A re-pair is a new epoch; a retry of the same pairing is not.
        val isRepair = checked && probedEpoch != sessionEpoch
        if (probedEpoch != sessionEpoch) autoRetries = 0
        probedEpoch = sessionEpoch
        val url = store.serverUrl()
        val token = store.token()
        val fingerprint = store.fingerprint()
        var newApi: SvcsApiClient? = null
        var newCaps: Capabilities? = null
        var problem: ServerProblem? = null
        var retryAfter: Int? = null
        if (!url.isNullOrBlank() && !token.isNullOrBlank()) {
            val client = SvcsApi(url, token, fingerprint)
            val probe = withContext(Dispatchers.IO) { client.probe() }
            if (probe is ProbeResult.Ok) {
                newApi = client
                newCaps = probe.capabilities
            } else {
                problem = serverProblemFor(probe)
                retryAfter = (probe as? ProbeResult.RateLimited)?.retryAfterSeconds
            }
        }
        api = newApi
        caps = newCaps
        serverProblem = problem
        retryAfterSeconds = retryAfter
        if (problem == null) autoRetries = 0
        checked = true
        if (newApi == null && tab == Tab.SERVER) tab = Tab.COMPRESS
        // Land in the app after a successful save; the pairing screen's
        // SAVE & OPEN button promises exactly this.
        if (newApi != null && (isRepair || tab == Tab.MORE)) {
            tab = Tab.SERVER
            serverTab = ServerTab.HOME
        }
    }

    // Retry a failure that retrying can fix, backing off, and again whenever
    // the app comes back to the foreground.
    LaunchedEffect(serverProblem, probeAttempt) {
        val problem = serverProblem ?: return@LaunchedEffect
        if (problem.needsRepair) return@LaunchedEffect
        delay(retryDelaySeconds(autoRetries, retryAfterSeconds) * 1000)
        autoRetries++
        probeAttempt++
    }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        if (serverProblem?.needsRepair == false) probeAttempt++
    }

    // M5 slice: notify when a server job finishes. Polls /api/jobs/recent
    // every 10s while the app process lives; the FIRST result only baselines
    // (jobs that finished before the app opened are history, not news).
    // Closed-app push transport remains open work per MOBILE-ARCHITECTURE.
    val appContext = context.applicationContext
    LaunchedEffect(sessionEpoch) {
        var lastSeen: Double? = null
        var baselined = false
        var lastEvent: String? = null
        var eventBaselined = false
        while (true) {
            val client = api
            if (client != null) {
                val r = withContext(Dispatchers.IO) { client.jobsRecent(1) }
                if (r is Fetched.Ok) {
                    val newest = r.value.jobs.firstOrNull()
                    val ts = newest?.endedAt
                    if (!baselined) {
                        lastSeen = ts
                        baselined = true
                    } else if (newest != null && ts != null && ts != lastSeen) {
                        lastSeen = ts
                        JobNotifier.notifyJobDone(
                            appContext, newest.label, newest.status, newest.kind)
                    }
                }
                // R6 Track A4: behavior events ride the same poll cadence.
                val er = withContext(Dispatchers.IO) { client.eventsRecent(1) }
                if (er is Fetched.Ok) {
                    val ev = er.value.events.firstOrNull()
                    val et = ev?.wallTime
                    if (!eventBaselined) {
                        lastEvent = et
                        eventBaselined = true
                    } else if (ev != null && et != null && et != lastEvent) {
                        lastEvent = et
                        JobNotifier.notifyJobDone(
                            appContext, ev.headline(), "detected")
                    }
                }
            }
            delay(10_000)
        }
    }

    if (!checked) {
        // First launch only: an honest loading state, not a bare wordmark.
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                Text("SVCS", style = MaterialTheme.typography.displaySmall)
                CircularProgressIndicator()
                Text(
                    "CONNECTING TO SERVER...",
                    style = MaterialTheme.typography.labelSmall,
                )
            }
        }
        return
    }

    // Fall roadmap Phase 1: COMPRESS and MORE are always available - COMPRESS
    // needs no server at all, and MORE is how you pair one in the first
    // place. Everything else ("Server Mode") only appears once paired.
    // Previously an unpaired phone showed nothing but the pairing screen;
    // that's no longer true now that the app does something useful on its
    // own. See STANDALONE-COMPRESSOR-ROADMAP.md section 3.
    val visibleTabs = if (api == null) {
        listOf(Tab.COMPRESS, Tab.SAVED, Tab.MORE)
    } else {
        Tab.entries.toList()
    }

    Scaffold(
        topBar = {
            serverProblem?.let { problem ->
                ServerProblemBanner(
                    problem = problem,
                    onRetry = { autoRetries = 0; probeAttempt++ },
                    onOpenSettings = { tab = Tab.MORE },
                )
            }
        },
        bottomBar = {
            // Icons from the design mockup's bottom bar (SvcsIcons). Before the
            // 2026-09-23 UI pass this passed icon = {} and showed an empty
            // indicator pill over bare labels. At most four tabs now, so every
            // label always shows.
            Column {
                Box(Modifier.fillMaxWidth().height(1.dp).background(SvcsBorder))
                NavigationBar(containerColor = SvcsSurface, tonalElevation = 0.dp) {
                    visibleTabs.forEach { t ->
                        NavigationBarItem(
                            selected = tab == t,
                            onClick = { tab = t },
                            icon = { Icon(t.icon, contentDescription = t.label, modifier = Modifier.size(22.dp)) },
                            label = { Text(t.label, style = MaterialTheme.typography.labelSmall, maxLines = 1) },
                            alwaysShowLabel = true,
                            colors = NavigationBarItemDefaults.colors(
                                selectedIconColor = SvcsAmber,
                                selectedTextColor = SvcsAmber,
                                indicatorColor = SvcsAmberContainer,
                                unselectedIconColor = SvcsTextDim,
                                unselectedTextColor = SvcsTextDim,
                            ),
                        )
                    }
                }
            }
        },
    ) { padding ->
        Box(Modifier.fillMaxSize().padding(padding)) {
            // The ViewModel keys carry sessionEpoch so re-pairing discards the
            // cached ones. They hold an SvcsApi bound to the token that was in
            // force when they were created, and a stale one would keep 401ing
            // against a credential the user has already replaced. COMPRESS is
            // deliberately NOT keyed on sessionEpoch - it has nothing to do
            // with pairing, and a re-pair should not interrupt a running
            // on-device compression job.
            when (tab) {
                Tab.COMPRESS -> CompressScreen(vm = compressVm)
                Tab.SAVED -> CompressLibraryScreen(vm = viewModel(key = "saved"))
                Tab.MORE -> ServerSettingsScreen(
                    onCredentialsSaved = { sessionEpoch++ })
                Tab.SERVER -> {
                    // `client` gives Kotlin the smart-cast; SERVER is only in
                    // the bar while a server is paired.
                    val client = api
                    if (client != null) {
                        ServerScreen(
                            client = client,
                            caps = caps,
                            store = store,
                            sessionEpoch = sessionEpoch,
                            selected = serverTab,
                            onSelect = { serverTab = it },
                        )
                    }
                }
            }
        }
    }
}

/** One line over every tab while a saved pairing cannot be used. */
@Composable
private fun ServerProblemBanner(problem: ServerProblem, onRetry: () -> Unit, onOpenSettings: () -> Unit) {
    Row(
        Modifier
            .fillMaxWidth()
            .background(SvcsSurface)
            .statusBarsPadding()
            .padding(horizontal = 12.dp, vertical = 8.dp)
            .semantics { liveRegion = LiveRegionMode.Polite },
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            problem.message,
            style = MaterialTheme.typography.bodySmall,
            color = SvcsOrange,
            modifier = Modifier.weight(1f),
        )
        if (problem.needsRepair) {
            TextButton(onClick = onOpenSettings) { Text("Open MORE", color = SvcsAmber) }
        } else {
            TextButton(onClick = onRetry) { Text("Retry now", color = SvcsAmber) }
        }
    }
}
