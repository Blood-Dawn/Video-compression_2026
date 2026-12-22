package org.svcs.mobile.ui.server.settings

import androidx.compose.foundation.layout.Row
import androidx.compose.material3.Switch
import androidx.compose.ui.Alignment
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.ui.unit.dp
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

// Self contained sections of the server settings screen.

/**
 * One labelled switch, used by the auto-compress toggle and by every push
 * switch. Extracted when the third hand-rolled Row of the same shape appeared.
 */
@Composable
internal fun SettingSwitchRow(
    title: String,
    subtitle: String?,
    checked: Boolean,
    onToggle: () -> Unit,
) {
    // The whole row is the switch, so TalkBack reads the title with the state
    // and the touch target is the full row, not just the thumb.
    Row(
        verticalAlignment = Alignment.CenterVertically,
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
        Switch(checked = checked, onCheckedChange = null)
    }
}

@Composable
internal fun CapabilitiesCard(caps: Capabilities) {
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
internal fun AppUpdateSection() {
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
