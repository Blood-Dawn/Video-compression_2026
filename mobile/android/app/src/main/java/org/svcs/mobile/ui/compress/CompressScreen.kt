package org.svcs.mobile.ui.compress

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import org.svcs.mobile.ui.theme.SvcsTextBright
import org.svcs.mobile.ui.theme.SvcsTextDim
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics

/**
 * COMPRESS tab (Fall roadmap Phase 1): the standalone, server-free compressor.
 *
 * 2026-09-23 UI pass. One layout per state instead of one long column that
 * kept every control on screen in every state:
 *  - EMPTY: a single large "pick a video" target plus lifetime stats.
 *  - CONFIGURE: the source, a quality-or-size-limit switch that shows only
 *    the relevant options, an estimated result (and a warning when a preset
 *    would make the file BIGGER), options, and a COMPRESS button pinned to
 *    the bottom so it's never scrolled away.
 *  - RUNNING: a hero readout (percent, stage, elapsed, time left).
 *  - DONE: the result on its own: before/after, savings, share first.
 *  - FAILED: what went wrong and a way back.
 * Visual language is the imported SVCS design (panels, mono labels, Bebas
 * numbers, amber action); see ui/components/SvcsComponents.kt.
 *
 * Author: Bloodawn (KheivenD), 2026-09-22 (Fall roadmap Phase 1); UI pass 2026-09-23.
 */
private enum class CompressView { EMPTY, CONFIGURE, RUNNING, DONE, FAILED }

private fun viewFor(s: CompressState) = when {
    s.phase == JobPhase.FAILED -> CompressView.FAILED
    s.phase == JobPhase.RUNNING -> CompressView.RUNNING
    s.phase == JobPhase.DONE -> CompressView.DONE
    s.pickedUri == null -> CompressView.EMPTY
    else -> CompressView.CONFIGURE
}

@Composable
fun CompressScreen(vm: CompressViewModel) {
    val s by vm.state.collectAsState()
    val lifetime by vm.lifetime.collectAsState()
    val pickVideo = rememberLauncherForActivityResult(
        ActivityResultContracts.OpenDocument(),
    ) { uri -> uri?.let(vm::onVideoPicked) }
    val pick = { pickVideo.launch(arrayOf("video/*")) }

    AnimatedContent(
        targetState = viewFor(s),
        transitionSpec = {
            (fadeIn(androidx.compose.animation.core.tween(220)) +
                slideInVertically(androidx.compose.animation.core.tween(220)) { it / 24 }) togetherWith
                fadeOut(androidx.compose.animation.core.tween(150))
        },
        label = "compressView",
    ) { view ->
        when (view) {
            CompressView.EMPTY -> EmptyView(lifetime, onPick = pick)
            CompressView.CONFIGURE -> ConfigureView(s, vm, onPick = pick)
            CompressView.RUNNING -> RunningView(s, vm)
            CompressView.DONE -> DoneView(s, vm)
            CompressView.FAILED -> FailedView(s, onRetry = { vm.reset(); pick() }, onBack = vm::reset)
        }
    }
}

@Composable
internal fun ScreenHeader(title: String, subtitle: String = "") {
    Column(Modifier.fillMaxWidth()) {
        Text(title, style = MaterialTheme.typography.titleLarge, color = SvcsTextBright, modifier = Modifier.semantics { heading() })
        if (subtitle.isNotEmpty()) {
            Text(subtitle.uppercase(), style = MaterialTheme.typography.labelSmall, color = SvcsTextDim)
        }
    }
}

// EMPTY
