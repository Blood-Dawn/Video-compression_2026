package org.svcs.mobile.ui.server.live

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.LifecycleEventObserver
import androidx.media3.exoplayer.ExoPlayer
import org.svcs.mobile.security.InputSafety
import org.svcs.mobile.ui.components.SurfaceCard
import org.svcs.mobile.ui.theme.SvcsAmber
import org.svcs.mobile.ui.theme.SvcsGreen
import org.svcs.mobile.ui.theme.SvcsRed
import org.svcs.mobile.ui.theme.SvcsTextDim

/**
 * LIVE tab (M3): the annotated stream, played on-device.
 *
 * The player is only ever constructed against a playlist the ViewModel has
 * already confirmed is serving segments. See LiveViewModel for why: there is a
 * measured ~3.2s window after the stream starts where the playlist 404s, which
 * is longer than ExoPlayer's default retry budget.
 *
 * Author: Bloodawn (KheivenD), 2026-07-19 (M3).
 */
@Composable
fun LiveScreen(vm: LiveViewModel) {
    val s by vm.state.collectAsState()

    val lifecycleOwner = LocalLifecycleOwner.current

    // Attach/detach is driven by BOTH the composable's lifetime and the
    // process lifecycle, because they fail differently:
    //
    //   * switching tabs disposes this composable but does NOT stop the
    //     activity, so onDispose is the only signal;
    //   * backgrounding the app stops the activity but leaves the composable
    //     composed, so ON_STOP is the only signal.
    //
    // Handling only the first left a backgrounded phone holding the single
    // server-wide stream slot until the server's 30s watchdog reaped it, after
    // which the UI came back still claiming STREAMING over a dead picture.
    //
    // addObserver dispatches ON_START immediately when the owner is already
    // started, which is what performs the initial attach on first composition.
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> vm.onAppear()
                Lifecycle.Event.ON_STOP -> vm.onLeave()
                else -> Unit
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
            vm.onLeave()
        }
    }

    Column(
        Modifier.fillMaxSize().padding(horizontal = 12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text("LIVE", style = MaterialTheme.typography.displaySmall,
            modifier = Modifier.padding(top = 12.dp))

        when (val st = s) {
            is LiveState.Idle -> SourcePrompt(
                initial = st.lastSource,
                onStart = { vm.start(it) },
            )

            is LiveState.Starting -> ConnectingCard(st.elapsedS)

            is LiveState.Ready -> StreamingView(st, vm)

            is LiveState.Error -> StreamError(st, vm)
        }
    }
}

@Composable
private fun ConnectingCard(elapsedS: Int) {
    SurfaceCard {
        Text("CONNECTING", style = MaterialTheme.typography.titleMedium,
            color = SvcsAmber)
        LinearProgressIndicator(
            modifier = Modifier.fillMaxWidth().padding(top = 10.dp))
        Text(
            // Naming the reason keeps a normal 3s wait from reading as
            // a hang, and matches what the server is actually doing.
            "Waiting for the first video segment. The encoder writes " +
                "one every 2 seconds, so this usually takes a few " +
                "seconds. (${elapsedS}s)",
            style = MaterialTheme.typography.bodyMedium,
            color = SvcsTextDim,
            modifier = Modifier.padding(top = 8.dp),
        )
    }
}

@Composable
private fun StreamingView(st: LiveState.Ready, vm: LiveViewModel) {
    LivePlayerSurface(url = st.url, vm = vm)
    Row(
        Modifier.fillMaxWidth().padding(top = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text("STREAMING", style = MaterialTheme.typography.labelSmall,
            color = SvcsGreen, modifier = Modifier.weight(1f))
        Text(st.cameraId, style = MaterialTheme.typography.labelSmall,
            color = SvcsTextDim)
    }
    st.sourceLabel?.takeIf { it.isNotBlank() }?.let {
        Text(
            // Never draw a camera password on screen.
            InputSafety.redactCameraUrl(it),
            style = MaterialTheme.typography.bodyMedium,
            color = SvcsTextDim,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
    if (!st.weStartedIt) {
        Text(
            "This stream was already running on the server. " +
                "Leaving this tab will not stop it.",
            style = MaterialTheme.typography.bodyMedium,
            color = SvcsTextDim,
        )
    }
    OutlinedButton(onClick = { vm.stopStream() }) { Text("STOP STREAM") }
}

@Composable
private fun StreamError(st: LiveState.Error, vm: LiveViewModel) {
    SurfaceCard {
        Text("NOT STREAMING", style = MaterialTheme.typography.titleMedium,
            color = SvcsRed)
        Text(st.message, style = MaterialTheme.typography.bodyMedium,
            color = SvcsTextDim, modifier = Modifier.padding(top = 6.dp))
    }
    // A revoked token is not fixed by starting another stream, so
    // offering the source form would send the user in a loop. The
    // fix is under MORE, and the only useful thing here is to say
    // so and let them re-check once they have done it.
    if (st.needsRepair) {
        OutlinedButton(onClick = { vm.onAppear() }) { Text("RETRY") }
    } else {
        SourcePrompt(initial = st.lastSource, onStart = { vm.start(it) })
    }
}

@Composable
private fun SourcePrompt(initial: String, onStart: (String) -> Unit) {
    var text by remember(initial) { mutableStateOf(initial) }
    SurfaceCard {
        Text("CAMERA SOURCE", style = MaterialTheme.typography.labelSmall,
            color = SvcsAmber)
        OutlinedTextField(
            value = text,
            onValueChange = { text = it },
            singleLine = true,
            modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
            placeholder = { Text("rtsp://192.168.1.50:554/stream1") },
        )
        Text(
            "An RTSP address, or a webcam index like 0 for a camera attached " +
                "to the server.",
            style = MaterialTheme.typography.bodyMedium,
            color = SvcsTextDim,
            modifier = Modifier.padding(top = 6.dp),
        )
        Button(
            onClick = { onStart(text) },
            modifier = Modifier.padding(top = 10.dp),
        ) { Text("START STREAM") }
    }
}
