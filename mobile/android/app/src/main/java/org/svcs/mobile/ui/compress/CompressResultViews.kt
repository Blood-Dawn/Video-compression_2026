package org.svcs.mobile.ui.compress

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import org.svcs.mobile.ui.components.SvcsIcons
import org.svcs.mobile.ui.components.SvcsPanel
import org.svcs.mobile.ui.components.SvcsPrimaryButton
import org.svcs.mobile.ui.components.SvcsProgressBar
import org.svcs.mobile.ui.components.SvcsSecondaryButton
import org.svcs.mobile.ui.components.SvcsStat
import org.svcs.mobile.ui.components.SvcsStatusPill
import org.svcs.mobile.ui.savedPercent
import org.svcs.mobile.ui.theme.SvcsAmber
import org.svcs.mobile.ui.theme.SvcsBorderBright
import org.svcs.mobile.ui.theme.SvcsDisplay
import org.svcs.mobile.ui.theme.SvcsGreen
import org.svcs.mobile.ui.theme.SvcsMono
import org.svcs.mobile.ui.theme.SvcsOrange
import org.svcs.mobile.ui.theme.SvcsRed
import org.svcs.mobile.ui.theme.SvcsTeal
import org.svcs.mobile.ui.theme.SvcsText
import org.svcs.mobile.ui.theme.SvcsTextBright
import org.svcs.mobile.ui.theme.SvcsTextDim
import org.svcs.mobile.ui.VideoIntents
import org.svcs.mobile.ui.clock
import org.svcs.mobile.ui.humanBytes

// The COMPRESS tab during and after a run.

@Composable
internal fun RunningView(s: CompressState, vm: CompressViewModel) {
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) {
        while (true) {
            now = System.currentTimeMillis()
            delay(1000)
        }
    }
    val elapsed = if (s.startedAtMs > 0) now - s.startedAtMs else 0L
    val p = s.progressPercent
    val eta = if (!s.analyzing && p in 3..99 && elapsed > 2000) elapsed * (100 - p) / p else null

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        ScreenHeader("COMPRESS", "Working on it")
        SvcsPanel(modifier = Modifier.fillMaxWidth(), accent = SvcsAmber) {
            SvcsStatusPill(if (s.analyzing) "Checking for activity" else "Encoding", SvcsAmber, live = true)
            Spacer(Modifier.height(14.dp))
            Row(
                verticalAlignment = Alignment.Bottom,
                modifier = Modifier.clearAndSetSemantics {
                    contentDescription = if (s.analyzing) "Checking the video for activity" else "Compression progress, $p percent"
                    if (!s.analyzing) progressBarRangeInfo = ProgressBarRangeInfo(p / 100f, 0f..1f)
                },
            ) {
                Text(
                    if (s.analyzing) "--" else "$p",
                    fontFamily = SvcsDisplay,
                    fontSize = 88.sp,
                    lineHeight = 80.sp,
                    color = SvcsTextBright,
                )
                Text("%", fontFamily = SvcsDisplay, fontSize = 32.sp, color = SvcsAmber, modifier = Modifier.padding(bottom = 10.dp, start = 4.dp))
            }
            Text(
                (s.pickedName ?: "video").uppercase(),
                style = MaterialTheme.typography.labelSmall,
                color = SvcsTextDim,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            Spacer(Modifier.height(12.dp))
            SvcsProgressBar(if (s.analyzing) 0f else p / 100f)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            SvcsStat("Elapsed", clock(elapsed), Modifier.weight(1f), accent = SvcsTeal)
            SvcsStat("Time left", eta?.let(::clock) ?: "--", Modifier.weight(1f), accent = SvcsAmber)
        }
        SvcsSecondaryButton("Cancel", onClick = vm::cancel, icon = SvcsIcons.Stop, danger = true, modifier = Modifier.fillMaxWidth())
        Text(
            "You can leave the app. It keeps going, and progress stays in your notifications.",
            style = MaterialTheme.typography.bodySmall,
            color = SvcsTextDim,
        )
    }
}

// DONE

@Composable
internal fun DoneView(s: CompressState, vm: CompressViewModel) {
    val context = LocalContext.current
    val before = s.pickedSizeBytes
    val after = s.outputBytes
    val known = before > 0 && after > 0
    val savedPct = if (known) savedPercent(before, after) else 0

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        // No file and a size means the worker threw a bigger copy away.
        val notSaved = s.outputUri == null && known && after >= before
        ScreenHeader("COMPRESS", if (notSaved) "Kept your original" else "Saved to Movies/SVCS")
        SvcsPanel(modifier = Modifier.fillMaxWidth(), accent = SvcsGreen) {
            SvcsStatusPill("Done", SvcsGreen)
            Spacer(Modifier.height(12.dp))
            if (notSaved) {
                Text(
                    "The compressed copy came out no smaller (${humanBytes(after)} against ${humanBytes(before)}), so it was not saved.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = SvcsText,
                )
            } else if (known) {
                Row(
                    verticalAlignment = Alignment.Bottom,
                    modifier = Modifier.clearAndSetSemantics {
                        contentDescription = if (savedPct >= 5) "$savedPct percent smaller" else if (savedPct >= 0) "Barely smaller, $savedPct percent" else "${-savedPct} percent larger"
                    },
                ) {
                    Text(
                        if (savedPct >= 5) "-$savedPct%" else if (savedPct >= 0) "$savedPct%" else "+${-savedPct}%",
                        fontFamily = SvcsDisplay,
                        fontSize = 80.sp,
                        lineHeight = 76.sp,
                        color = if (savedPct >= 5) SvcsGreen else if (savedPct >= 0) SvcsTextDim else SvcsOrange,
                    )
                    Spacer(Modifier.width(10.dp))
                    Text(
                        if (savedPct >= 0) "SMALLER" else "LARGER",
                        style = MaterialTheme.typography.labelMedium,
                        color = SvcsTextDim,
                        modifier = Modifier.padding(bottom = 12.dp),
                    )
                }
                if (savedPct in 0..4) {
                    Spacer(Modifier.height(8.dp))
                    Text(
                        "This video was already compact, so there was little to save. Try Low quality or a size limit.",
                        style = MaterialTheme.typography.bodySmall,
                        color = SvcsOrange,
                    )
                }
                Spacer(Modifier.height(12.dp))
                SizeBar("Original", before, 1f, SvcsBorderBright)
                Spacer(Modifier.height(8.dp))
                SizeBar("Compressed", after, (after.toFloat() / before).coerceIn(0.02f, 1f), SvcsGreen)
            } else {
                Text("FINISHED", fontFamily = SvcsDisplay, fontSize = 48.sp, color = SvcsGreen)
            }
            s.smartCompressActivityDetected?.let { hadActivity ->
                Spacer(Modifier.height(12.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(SvcsIcons.Smart, contentDescription = null, tint = SvcsAmber, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(8.dp))
                    Text(
                        when {
                            !hadActivity -> "Smart Compress found nothing happening and squeezed it harder."
                            s.roiRegions == 1 -> "Smart Compress found activity and gave that part of the picture more of the bitrate."
                            s.roiRegions > 1 -> "Smart Compress found activity and gave those ${s.roiRegions} areas more of the bitrate."
                            else -> "Smart Compress found activity, so it kept full quality."
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = SvcsText,
                    )
                }
            }
            if (s.usedFallback) {
                Spacer(Modifier.height(8.dp))
                Text(
                    "This phone's encoder needed a safer resolution or codec to finish, so quality may be lower than requested.",
                    style = MaterialTheme.typography.bodySmall,
                    color = SvcsOrange,
                )
            } else if (s.encoderNote != null) {
                // The encoder finished, but with less than was asked for.
                Spacer(Modifier.height(8.dp))
                Text(s.encoderNote, style = MaterialTheme.typography.bodySmall, color = SvcsOrange)
            }
        }
        s.outputUri?.let { out ->
            SvcsPrimaryButton(
                "Share",
                icon = SvcsIcons.Share,
                onClick = { VideoIntents.share(context, out) },
            )
            SendToDesktop(out)
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                SvcsSecondaryButton(
                    "Play",
                    icon = SvcsIcons.Play,
                    modifier = Modifier.weight(1f),
                    onClick = { VideoIntents.play(context, out) },
                )
                SvcsSecondaryButton("New video", icon = SvcsIcons.Video, modifier = Modifier.weight(1f), onClick = vm::reset)
            }
        } ?: SvcsSecondaryButton("New video", icon = SvcsIcons.Video, modifier = Modifier.fillMaxWidth(), onClick = vm::reset)
    }
}

@Composable
internal fun SizeBar(label: String, bytes: Long, fraction: Float, color: Color) {
    Column(Modifier.clearAndSetSemantics { contentDescription = "$label, ${humanBytes(bytes)}" }) {
        Row {
            Text(label.uppercase(), style = MaterialTheme.typography.labelSmall, color = SvcsTextDim, modifier = Modifier.weight(1f))
            Text(humanBytes(bytes), fontFamily = SvcsMono, fontSize = 12.sp, color = SvcsTextBright)
        }
        Spacer(Modifier.height(4.dp))
        SvcsProgressBar(fraction, color)
    }
}

// FAILED

@Composable
internal fun FailedView(s: CompressState, onRetry: () -> Unit, onBack: () -> Unit) {
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        ScreenHeader("COMPRESS", "Something went wrong")
        SvcsPanel(modifier = Modifier.fillMaxWidth(), accent = SvcsRed) {
            SvcsStatusPill("Failed", SvcsRed)
            Spacer(Modifier.height(12.dp))
            Text("COULDN'T COMPRESS THIS ONE", fontFamily = SvcsDisplay, fontSize = 28.sp, color = SvcsTextBright)
            Spacer(Modifier.height(4.dp))
            Text(s.error ?: "Unknown error.", style = MaterialTheme.typography.bodyMedium, color = SvcsText)
        }
        SvcsPrimaryButton("Choose a video", onClick = onRetry, icon = SvcsIcons.Video)
        SvcsSecondaryButton("Back", onClick = onBack, modifier = Modifier.fillMaxWidth())
    }
}
