package org.svcs.mobile.ui.server.settings

import org.svcs.mobile.compress.EncoderCapabilities
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel
import org.svcs.mobile.net.Capabilities
import org.svcs.mobile.ui.theme.SvcsGreen
import org.svcs.mobile.ui.theme.SvcsRed
import org.svcs.mobile.ui.theme.SvcsTextDim
import org.svcs.mobile.ui.theme.SvcsYellow
import androidx.compose.ui.platform.LocalContext
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.selection.toggleable
import androidx.compose.ui.semantics.Role
import kotlinx.coroutines.launch
import org.svcs.mobile.update.UpdateChecker
import org.svcs.mobile.update.UpdateManager
import org.svcs.mobile.update.UpdatePhase

/**
 * The pairing screen: server address, device token, Test, Save.
 *
 * This is the whole of M1.1. It is kept to one screen on purpose, because it
 * is the first Android code in a Python repo and the risk is in the toolchain,
 * not the UI.
 *
 * Author: Bloodawn (KheivenD), 2026-07-18 (M1.1).
 */
@Composable
fun ServerSettingsScreen(
    vm: ServerSettingsViewModel = viewModel(),
    /**
     * Fired after credentials are saved, so the shell can rebuild its API
     * client. Re-pairing is worthless if the rest of the app keeps using the
     * client it built at launch with the old token.
     */
    onCredentialsSaved: () -> Unit = {},
) {
    val state by vm.state.collectAsState()

    // One-shot save event (0.3.1 fix). The ViewModel outlives this screen, so
    // saveCount is STATE, not an event: after the first save it stays > 0
    // forever, and the old `if (saveCount > 0) fire` replayed the callback on
    // every later visit to MORE. The shell responded by rebuilding the whole
    // session, which remounted this screen, which replayed the callback again,
    // an infinite teardown loop that looked like the screen glitching. The
    // baseline records the count at first composition and only a LATER
    // increment (a save the user just performed here) fires the callback once.
    // Author: Bloodawn (KheivenD), 2026-08-16 (0.3.1 glitch fix).
    var savedBaseline by remember { mutableStateOf<Int?>(null) }
    LaunchedEffect(state.saveCount) {
        val baseline = savedBaseline
        if (baseline == null) {
            savedBaseline = state.saveCount
        } else if (state.saveCount > baseline) {
            savedBaseline = state.saveCount
            onCredentialsSaved()
        }
    }

    Scaffold { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(20.dp)
                .verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Text("SVCS", style = MaterialTheme.typography.displaySmall)
            Text(
                "SELECTIVE VIDEO COMPRESSION SYSTEM",
                style = MaterialTheme.typography.labelSmall,
                color = SvcsTextDim,
            )

            // Since 1.0.0-beta most people never pair a server, and this tab
            // used to open straight onto SERVER ADDRESS / ACCESS TOKEN with no
            // word on why. Say what it's for, and that it's optional.
            org.svcs.mobile.ui.components.SvcsPanel(
                modifier = Modifier.fillMaxWidth(),
                accent = org.svcs.mobile.ui.theme.SvcsTeal,
                contentPadding = 12.dp,
            ) {
                Text("SERVER MODE - OPTIONAL", style = MaterialTheme.typography.labelSmall, color = org.svcs.mobile.ui.theme.SvcsTeal)
                Text(
                    "Compressing needs none of this. Pair with an SVCS desktop server only " +
                        "if you have one, to also browse its library, watch live cameras and " +
                        "get event alerts.",
                    style = MaterialTheme.typography.bodySmall,
                )
            }

            // Pairing code: the dashboard's Pair panel shows a QR code. SCAN
            // QR CODE reads it with the in-app scanner (CameraX + ZXing, no
            // Play Services) and fills address, token and certificate in one
            // go, then tests the connection. Pasting the svcs://pair link
            // still works too.
            var pairingCode by remember { mutableStateOf("") }
            var codeError by remember { mutableStateOf<String?>(null) }
            var scanning by remember { mutableStateOf(false) }
            if (scanning) {
                PairingQrScanner(
                    onResult = { code ->
                        scanning = false
                        if (vm.applyPairingCode(code)) {
                            codeError = null
                            vm.testConnection()
                        } else {
                            codeError = "That is not a valid SVCS pairing code."
                        }
                    },
                    onDismiss = { scanning = false },
                )
            }
            Button(
                onClick = { scanning = true },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("SCAN QR CODE") }
            OutlinedTextField(
                value = pairingCode,
                onValueChange = { v ->
                    pairingCode = v
                    codeError = null
                    if (v.trim().startsWith("svcs://")) {
                        if (vm.applyPairingCode(v)) pairingCode = "" else codeError = "That is not a valid SVCS pairing code."
                    }
                },
                label = { Text("PAIRING CODE (OPTIONAL)") },
                placeholder = { Text("svcs://pair?...") },
                singleLine = true,
                isError = codeError != null,
                supportingText = { codeError?.let { Text(it, color = SvcsRed) } },
                modifier = Modifier.fillMaxWidth(),
            )

            OutlinedTextField(
                value = state.serverUrl,
                onValueChange = vm::onServerUrlChanged,
                label = { Text("SERVER ADDRESS") },
                placeholder = { Text("http://192.168.1.42:5000") },
                singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                isError = state.urlError != null,
                supportingText = {
                    state.urlError?.let { Text(it, color = SvcsRed) }
                },
                modifier = Modifier.fillMaxWidth(),
            )

            OutlinedTextField(
                value = state.token,
                onValueChange = vm::onTokenChanged,
                label = { Text("ACCESS TOKEN") },
                placeholder = { Text("svcs_...") },
                singleLine = true,
                visualTransformation = PasswordVisualTransformation(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                modifier = Modifier.fillMaxWidth(),
            )
            Text(
                "Create a token on the dashboard under Settings. It is shown " +
                    "once. Credentials are sent only to your own SVCS server " +
                    "and are never logged.",
                style = MaterialTheme.typography.bodyMedium,
                color = SvcsTextDim,
            )

            OutlinedTextField(
                value = state.fingerprint,
                onValueChange = vm::onFingerprintChanged,
                label = { Text("CERTIFICATE FINGERPRINT (HTTPS)") },
                placeholder = { Text("64 hex characters, from the Pair panel") },
                isError = state.fingerprintError != null,
                supportingText = state.fingerprintError?.let { e -> { Text(e) } },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            Text(
                "Use an https:// address and paste the fingerprint to encrypt the " +
                    "link. The phone then trusts only that certificate, so nobody " +
                    "else on the Wi-Fi can read your token or video.",
                style = MaterialTheme.typography.bodySmall,
                color = SvcsTextDim,
            )

            Button(
                onClick = vm::testConnection,
                enabled = !state.busy && state.serverUrl.isNotBlank() &&
                    state.token.isNotBlank(),
                modifier = Modifier.fillMaxWidth(),
            ) {
                if (state.busy) {
                    CircularProgressIndicator(modifier = Modifier.padding(end = 8.dp))
                }
                Text(if (state.busy) "TESTING..." else "TEST CONNECTION")
            }

            // An unsaved re-pair can be dropped without leaving the screen.
            if (state.savedUrl.isNotBlank() &&
                (state.serverUrl != state.savedUrl || state.token != state.savedToken ||
                    state.fingerprint != state.savedFingerprint)
            ) {
                TextButton(onClick = vm::discardChanges, enabled = !state.busy) {
                    Text("DISCARD CHANGES")
                }
            }

            state.message?.let { msg ->
                Card(modifier = Modifier.fillMaxWidth()) {
                    Text(
                        msg,
                        modifier = Modifier.padding(12.dp),
                        color = if (state.ok) SvcsGreen else SvcsRed,
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }

            state.capabilities?.let { CapabilitiesCard(it) }

            // A public address is refused unless the user says so explicitly.
            // Deliberately a second, worded confirmation rather than a plain
            // toggle: this is the moment a user would otherwise publish their
            // camera footage to the internet without noticing.
            if (state.needsPublicConsent) {
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(12.dp)) {
                        Text(
                            "That address is not on a private network.",
                            style = MaterialTheme.typography.titleMedium,
                            color = SvcsYellow,
                        )
                        Text(
                            "SVCS speaks plain HTTP, so your token and your " +
                                "video would cross the public internet " +
                                "unencrypted. Use a VPN (WireGuard or " +
                                "Tailscale) instead. Continue only if you " +
                                "know this address is safe.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = SvcsTextDim,
                        )
                        TextButton(onClick = vm::confirmPublicAddress) {
                            Text("I understand, connect anyway")
                        }
                    }
                }
            }

            if (state.capabilities != null) {
                // The explicit "you are entering the app now" affordance. On a
                // working connection this saves the pairing and the shell then
                // lands on HOME; calling it SAVE alone left users staring at
                // this screen wondering how to get into the app.
                Button(
                    onClick = vm::save,
                    enabled = !state.busy,
                    modifier = Modifier.fillMaxWidth(),
                ) { Text("SAVE & OPEN") }
                Text(
                    "Saves this pairing and opens the dashboard.",
                    style = MaterialTheme.typography.labelSmall,
                    color = SvcsTextDim,
                )
            }

            // 0.8.0: upload behavior. Some operators want to upload now and
            // pick a mode later; the auto-compress is a choice, not a law.
            SettingSwitchRow(
                title = "Auto-compress uploads",
                subtitle = "When on, an uploaded video immediately compresses " +
                    "with mode 1. When off, it just lands in the server's " +
                    "uploads folder for later.",
                checked = state.autoCompressUpload,
                onToggle = vm::toggleAutoCompress,
            )

            // R6 Track C (0.9.0): closed-app push. These settings live on the
            // SERVER, because the server is what posts to ntfy, so this is a
            // remote control rather than a phone preference. Hidden until the
            // pairing exists, since without it there is nothing to talk to.
            if (state.savedUrl.isNotBlank() && state.savedToken.isNotBlank()) {
                LaunchedEffect(state.savedUrl, state.savedToken) {
                    if (!state.pushLoaded) vm.loadPushConfig()
                }
                Card(modifier = Modifier.fillMaxWidth()) {
                    Column(
                        Modifier.padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Text("PHONE ALERTS WHILE SVCS IS CLOSED",
                            style = MaterialTheme.typography.labelSmall,
                            color = SvcsYellow)
                        Text(
                            "This app's own notifications stop when Android " +
                                "stops the app. To still hear about a line " +
                                "crossing, the server posts to an ntfy topic " +
                                "you host, and the ntfy app on this phone " +
                                "wakes up for it. Setup is in " +
                                "docs/architecture/PUSH-NOTIFICATIONS.md.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = SvcsTextDim,
                        )
                        OutlinedTextField(
                            value = state.pushTopicUrl,
                            onValueChange = vm::onPushTopicChanged,
                            label = { Text("NTFY TOPIC URL") },
                            placeholder = { Text("http://192.168.1.50:8080/svcs-a7f3c9d2") },
                            singleLine = true,
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = state.pushToken,
                            onValueChange = vm::onPushTokenChanged,
                            label = { Text("NTFY TOKEN") },
                            placeholder = {
                                Text(
                                    if (state.pushHasToken)
                                        "a token is stored, leave blank to keep it"
                                    else "optional, for a topic that needs auth",
                                )
                            },
                            singleLine = true,
                            visualTransformation = PasswordVisualTransformation(),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                            modifier = Modifier.fillMaxWidth(),
                        )
                        SettingSwitchRow(
                            title = "Send alerts to my ntfy topic",
                            subtitle = "Off by default. With no topic URL the " +
                                "server never opens a socket for this.",
                            checked = state.pushEnabled,
                            onToggle = vm::togglePushEnabled,
                        )
                        SettingSwitchRow(
                            title = "Compression finished or failed",
                            subtitle = null,
                            checked = state.pushOnJobs,
                            onToggle = vm::togglePushOnJobs,
                        )
                        SettingSwitchRow(
                            title = "Line crossings and loitering",
                            subtitle = null,
                            checked = state.pushOnEvents,
                            onToggle = vm::togglePushOnEvents,
                        )
                        androidx.compose.foundation.layout.Row(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            TextButton(
                                onClick = vm::testPush,
                                enabled = !state.pushBusy,
                                modifier = Modifier.weight(1f),
                            ) { Text(if (state.pushBusy) "WORKING..." else "SEND TEST") }
                            Button(
                                onClick = vm::savePushConfig,
                                // Not until this pairing's settings have loaded:
                                // saving before that would write defaults over
                                // what the server really has.
                                enabled = !state.pushBusy && state.pushLoaded,
                                modifier = Modifier.weight(1f),
                            ) { Text("SAVE ALERTS") }
                        }
                        state.pushMessage?.let { msg ->
                            Text(
                                msg,
                                style = MaterialTheme.typography.bodyMedium,
                                color = if (state.pushOk) SvcsGreen else SvcsRed,
                            )
                        }
                        Text(
                            "Alerts carry the event kind, camera id, and class " +
                                "label only. No plate text, no file paths, no " +
                                "camera credentials.",
                            style = MaterialTheme.typography.labelSmall,
                            color = SvcsTextDim,
                        )
                    }
                }
            }

            // The phone app's own version, so nobody mistakes the server
            // version shown on the CONNECTED card for the app's. Now inside an
            // About panel that also carries the licenses the app ships under
            // and bundles (fonts, detection model), which F-Droid reviewers
            // and the OFL/AGPL terms both expect to be findable in the app.
            org.svcs.mobile.ui.components.SvcsPanel(modifier = Modifier.fillMaxWidth(), contentPadding = 12.dp) {
                Text("ABOUT", style = MaterialTheme.typography.labelSmall, color = SvcsTextDim)
                Text(
                    "SVCS Mobile app " + org.svcs.mobile.BuildConfig.VERSION_NAME,
                    style = MaterialTheme.typography.titleSmall,
                )
                Text(
                    "Free and open source under AGPL-3.0. No ads, no analytics, no account.\n" +
                        "github.com/Blood-Dawn/Video-compression_2026",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsTextDim,
                )
                Text(
                    "Built with Jetpack Media3 and LiteRT (Apache-2.0). Smart Compress uses " +
                        "YOLOv8n by Ultralytics (AGPL-3.0). Fonts: Bebas Neue, Space Mono and " +
                        "Outfit (SIL Open Font License 1.1; license texts ship inside the app).",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsTextDim,
                )
            }

            // Fall 3.18: direct-APK-sideload auto-update. See
            // org.svcs.mobile.update.UpdateManager for the F-Droid gating
            // that keeps this a no-op notice on an F-Droid install.
            AppUpdateSection()

            // Phase 2: whether this phone's encoders can do region-of-interest
            // encoding (Android 15 FEATURE_Roi). It decides which Smart
            // Compress strategy a job gets, so it is worth being able to see.
            val encoderLines by androidx.compose.runtime.produceState(initialValue = emptyList<String>()) {
                value = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                    EncoderCapabilities.summary(EncoderCapabilities.all())
                }
            }
            if (encoderLines.isNotEmpty()) {
                org.svcs.mobile.ui.components.SvcsPanel(modifier = Modifier.fillMaxWidth(), contentPadding = 12.dp) {
                    Text("THIS PHONE'S ENCODERS", style = MaterialTheme.typography.labelSmall, color = SvcsTextDim)
                    encoderLines.forEach { line ->
                        Text(line, style = MaterialTheme.typography.bodySmall, color = SvcsTextDim)
                    }
                }
            }
        }
    }
}

/**
 * One labelled switch, used by the auto-compress toggle and by every push
 * switch. Extracted when the third hand-rolled Row of the same shape appeared.
 */
@Composable
private fun SettingSwitchRow(
    title: String,
    subtitle: String?,
    checked: Boolean,
    onToggle: () -> Unit,
) {
    // The whole row is the switch, so TalkBack reads the title with the state
    // and the touch target is the full row, not just the thumb.
    androidx.compose.foundation.layout.Row(
        verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 48.dp)
            .toggleable(value = checked, role = Role.Switch, onValueChange = { onToggle() }),
    ) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyMedium)
            subtitle?.let {
                Text(it, style = MaterialTheme.typography.labelSmall,
                    color = SvcsTextDim)
            }
        }
        androidx.compose.material3.Switch(checked = checked, onCheckedChange = null)
    }
}

@Composable
private fun CapabilitiesCard(caps: Capabilities) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            Modifier.padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Text("CONNECTED TO SERVER", style = MaterialTheme.typography.labelSmall,
                color = SvcsGreen)
            // This is the SERVER's version (the desktop install), not this
            // app's. The app's own version is printed at the foot of the
            // screen; showing a bare "SVCS 2.2.0" here read as the app version.
            Text("Server ${caps.app} ${caps.version}",
                style = MaterialTheme.typography.titleMedium)
            Text(caps.editionLabel, style = MaterialTheme.typography.bodyMedium,
                color = SvcsTextDim)
            val enabled = caps.features.filterValues { it }.keys.sorted()
            Text(
                "FEATURES: " + (enabled.joinToString(", ").ifEmpty { "none" }),
                style = MaterialTheme.typography.labelSmall,
                color = SvcsTextDim,
            )
            if (!caps.hasLive) {
                // The field edition registers no HLS blueprint at all, so the
                // LIVE tab must be hidden rather than 404 on every request.
                Text(
                    "This server has no live streaming, so the LIVE tab will " +
                        "be hidden.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = SvcsTextDim,
                )
            }
        }
    }
}

/**
 * Fall 3.18: the "check for updates" UI, living inside the ABOUT panel.
 * Mirrors the desktop Help panel's update flow: check (auto, on open),
 * then an explicit Download step, then an explicit Install step - never
 * skipping straight from "checked" to "installed". An F-Droid install
 * (see [UpdateManager.installedViaFDroid]) only ever reaches the first
 * branch below: a plain text notice pointing at F-Droid's own updater,
 * never a Download or Install button, per F-Droid's self-update policy.
 */
@Composable
private fun AppUpdateSection() {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val manager = remember { UpdateManager(context) }
    val state by manager.state.collectAsState()
    var checkResult by remember { mutableStateOf<UpdateChecker.UpdateCheckResult?>(null) }

    LaunchedEffect(Unit) {
        checkResult = manager.checkForUpdate()
    }

    Column(
        modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        val result = checkResult
        when {
            !state.selfUpdateAllowed && result?.updateAvailable == true -> {
                Text(
                    "Version " + (result.latestVersion ?: "?") + " is available. This copy " +
                        "was installed via F-Droid, so update it from there instead of in-app.",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsYellow,
                )
            }
            state.phase == UpdatePhase.CHECKING -> {
                Text(
                    "Checking for updates…",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsTextDim,
                )
            }
            state.phase == UpdatePhase.ERROR -> {
                Text(
                    state.error ?: "Update failed.",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsRed,
                )
                TextButton(onClick = { scope.launch { checkResult = manager.checkForUpdate() } }) {
                    Text("RETRY")
                }
            }
            state.phase == UpdatePhase.DOWNLOADING -> {
                val pct = if (state.totalBytes > 0) {
                    (state.downloadedBytes * 100 / state.totalBytes).toInt()
                } else null
                Text(
                    if (pct != null) "Downloading update… $pct%" else "Downloading update…",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsTextDim,
                )
            }
            state.phase == UpdatePhase.VERIFYING -> {
                Text(
                    "Verifying download…",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsTextDim,
                )
            }
            state.phase == UpdatePhase.READY -> {
                Text(
                    "Update " + (state.latestVersion ?: "") + " downloaded and verified.",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsGreen,
                )
                Button(onClick = {
                    if (manager.canRequestInstalls()) {
                        manager.installReadyUpdate()
                    } else {
                        context.startActivity(manager.unknownSourcesSettingsIntent())
                    }
                }) {
                    Text(if (manager.canRequestInstalls()) "INSTALL" else "ALLOW INSTALLS TO CONTINUE")
                }
            }
            result?.updateAvailable == true -> {
                Text(
                    "Version " + (result.latestVersion ?: "?") + " is available (you have " +
                        result.currentVersion + ").",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsTextDim,
                )
                Button(onClick = { scope.launch { manager.downloadUpdate(result) } }) {
                    Text("DOWNLOAD UPDATE")
                }
            }
            result?.checked == true -> {
                Text(
                    "You're up to date.",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsTextDim,
                )
            }
            else -> {
                Text(
                    "Tap to check for an update.",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsTextDim,
                )
            }
        }
        TextButton(onClick = { scope.launch { checkResult = manager.checkForUpdate() } }) {
            Text("CHECK FOR UPDATES")
        }
    }
}
