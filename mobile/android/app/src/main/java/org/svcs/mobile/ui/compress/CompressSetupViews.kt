package org.svcs.mobile.ui.compress

import android.util.Size
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import org.svcs.mobile.compress.CompressionMode
import org.svcs.mobile.compress.QualityPreset
import org.svcs.mobile.compress.QualityPresets
import org.svcs.mobile.compress.SizePresets
import org.svcs.mobile.compress.VideoCodecChoice
import org.svcs.mobile.ui.components.SvcsChip
import org.svcs.mobile.ui.components.SvcsIcons
import org.svcs.mobile.ui.components.SvcsPanel
import org.svcs.mobile.ui.components.SvcsPrimaryButton
import org.svcs.mobile.ui.components.SvcsSectionLabel
import org.svcs.mobile.ui.components.SvcsSegmented
import org.svcs.mobile.ui.components.SvcsStat
import org.svcs.mobile.ui.components.SvcsSwitchRow
import org.svcs.mobile.ui.components.VideoThumbnail
import org.svcs.mobile.ui.savedPercent
import org.svcs.mobile.ui.theme.SvcsAmber
import org.svcs.mobile.ui.theme.SvcsAmberContainer
import org.svcs.mobile.ui.theme.SvcsBg
import org.svcs.mobile.ui.theme.SvcsBorderCtl
import org.svcs.mobile.ui.theme.SvcsDisplay
import org.svcs.mobile.ui.theme.SvcsGreen
import org.svcs.mobile.ui.theme.SvcsOrange
import org.svcs.mobile.ui.theme.SvcsTeal
import org.svcs.mobile.ui.theme.SvcsText
import org.svcs.mobile.ui.theme.SvcsTextBright
import org.svcs.mobile.ui.theme.SvcsTextDim
import org.svcs.mobile.ui.clock
import org.svcs.mobile.ui.decimalMb
import org.svcs.mobile.ui.humanBytes
import androidx.compose.ui.semantics.semantics

// The COMPRESS tab before a run: the empty state and the settings.

@Composable
internal fun EmptyView(lifetime: CompressViewModel.Lifetime, onPick: () -> Unit) {
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        ScreenHeader("COMPRESS")
        SvcsPanel(accent = SvcsAmber, onClick = onPick, modifier = Modifier.fillMaxWidth()) {
            Column(
                Modifier.fillMaxWidth().heightIn(min = 250.dp).padding(vertical = 18.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center,
            ) {
                Box(
                    Modifier
                        .size(76.dp)
                        .clip(RoundedCornerShape(50))
                        .background(SvcsAmberContainer)
                        .border(1.dp, SvcsAmber, RoundedCornerShape(50)),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(SvcsIcons.Video, contentDescription = null, tint = SvcsAmber, modifier = Modifier.size(34.dp))
                }
                Spacer(Modifier.height(18.dp))
                Text("PICK A VIDEO", fontFamily = SvcsDisplay, fontSize = 34.sp, letterSpacing = 1.5.sp, color = SvcsTextBright)
                Spacer(Modifier.height(20.dp))
                androidx.compose.material3.Button(
                    onClick = onPick,
                    modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp),
                    shape = RoundedCornerShape(3.dp),
                    colors = androidx.compose.material3.ButtonDefaults.buttonColors(
                        containerColor = SvcsAmber,
                        contentColor = org.svcs.mobile.ui.theme.SvcsBg,
                    ),
                ) {
                    Text("Pick a video", style = MaterialTheme.typography.titleMedium)
                }
            }
        }
        if (lifetime.videos > 0) {
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                SvcsStat(
                    label = "Compressed",
                    value = lifetime.videos.toString(),
                    caption = if (lifetime.videos == 1) "video" else "videos",
                    accent = SvcsTeal,
                    modifier = Modifier.weight(1f),
                )
                SvcsStat(
                    label = "Space saved",
                    value = humanBytes(lifetime.bytesSaved),
                    caption = "on this phone",
                    accent = SvcsGreen,
                    captionColor = SvcsGreen,
                    modifier = Modifier.weight(1f),
                )
            }
        }
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Step("1", "Pick a video", Modifier.fillMaxWidth())
            Step("2", "Choose quality or a size limit", Modifier.fillMaxWidth())
            Step("3", "Share or save the result", Modifier.fillMaxWidth())
        }
    }
}

@Composable
internal fun Step(n: String, label: String, modifier: Modifier) {
    Row(
        modifier.padding(vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            Modifier.size(24.dp).border(1.dp, org.svcs.mobile.ui.theme.SvcsBorderCtl, RoundedCornerShape(50)),
            contentAlignment = Alignment.Center,
        ) {
            Text(n, style = MaterialTheme.typography.labelSmall, color = SvcsText)
        }
        Spacer(Modifier.width(12.dp))
        Text(label, style = MaterialTheme.typography.bodyMedium, color = SvcsTextDim)
    }
}

// CONFIGURE

internal fun qualityBlurb(p: QualityPreset): String {
    val mbps = p.targetBitrateBps / 1_000_000
    return when (p) {
        QualityPresets.HIGH -> "Keeps the original resolution at about $mbps Mbps. For videos you want to keep."
        QualityPresets.MEDIUM -> "Up to ${p.maxShortSidePx}p at about $mbps Mbps. A good balance for sharing."
        QualityPresets.LOW -> "Up to ${p.maxShortSidePx}p at about $mbps Mbps. Smallest files, still fine on a phone screen."
        else -> ""
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun ConfigureView(s: CompressState, vm: CompressViewModel, onPick: () -> Unit) {
    val sizeGoal = s.mode is CompressionMode.TargetSize
    Box(Modifier.fillMaxSize()) {
        Column(
            Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 104.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            ScreenHeader("COMPRESS")
            SourceCard(s, onChange = onPick)

            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                SvcsSectionLabel("Goal")
                SvcsSegmented(
                    options = listOf("Quality", "Size limit"),
                    selectedIndex = if (sizeGoal) 1 else 0,
                    onSelect = { vm.setGoal(sizeLimit = it == 1) },
                )
            }

            if (!sizeGoal) {
                val current = (s.mode as? CompressionMode.Quality)?.preset
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    QualityPresets.ALL.forEach { p ->
                        SvcsChip(p.label, selected = current == p, onClick = { vm.setQualityPreset(p) }, modifier = Modifier.weight(1f))
                    }
                }
                if (current != null) {
                    SvcsPanel(modifier = Modifier.fillMaxWidth(), contentPadding = 12.dp) {
                        Text(current.label.uppercase(), fontFamily = SvcsDisplay, fontSize = 19.sp, letterSpacing = 0.8.sp, color = SvcsAmber)
                        Text(qualityBlurb(current), style = MaterialTheme.typography.bodySmall, color = SvcsText)
                    }
                }
            } else {
                val current = (s.mode as? CompressionMode.TargetSize)?.preset
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    SizePresets.ALL.forEach { p ->
                        SvcsChip(
                            p.label,
                            selected = s.customSizeText.isEmpty() && current == p,
                            onClick = { vm.setSizePreset(p) },
                        )
                    }
                }
                OutlinedTextField(
                    value = s.customSizeText,
                    onValueChange = vm::setCustomSizeText,
                    label = { Text("Exact size in MB") },
                    placeholder = { Text("e.g. 8") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    singleLine = true,
                    shape = RoundedCornerShape(2.dp),
                    colors = OutlinedTextFieldDefaults.colors(
                        focusedBorderColor = SvcsAmber,
                        unfocusedBorderColor = SvcsBorderCtl,
                        focusedLabelColor = SvcsAmber,
                        cursorColor = SvcsAmber,
                    ),
                    modifier = Modifier.fillMaxWidth(),
                )
            }

            EstimatePanel(s, vm)

            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                SvcsSectionLabel("Format")
                SvcsSegmented(
                    options = listOf("H.265 smaller", "H.264 compatible"),
                    selectedIndex = if (s.codec == VideoCodecChoice.H265) 0 else 1,
                    onSelect = { vm.setCodec(if (it == 0) VideoCodecChoice.H265 else VideoCodecChoice.H264) },
                )
            }

            Column {
                SvcsSectionLabel("Options")
                SvcsSwitchRow(
                    title = "Smart Compress (beta)",
                    description = "Checks for people, vehicles and animals first. Footage where nothing happens gets squeezed harder.",
                    checked = s.smartCompress,
                    onCheckedChange = vm::setSmartCompress,
                    icon = SvcsIcons.Smart,
                )
                if (s.sourceHasAudio) {
                    SvcsSwitchRow(
                        title = "Remove audio",
                        description = "Silent output. With a size limit, the freed space goes to picture quality.",
                        checked = s.removeAudio,
                        onCheckedChange = vm::setRemoveAudio,
                        icon = SvcsIcons.Mute,
                    )
                }
            }
        }

        // Pinned action: never scrolled out of reach, with a fade so content
        // reads as passing under it rather than being cut off.
        Column(
            Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .background(Brush.verticalGradient(listOf(Color.Transparent, SvcsBg, SvcsBg)))
                .padding(start = 16.dp, end = 16.dp, top = 24.dp, bottom = 14.dp),
        ) {
            SvcsPrimaryButton(
                "Compress",
                onClick = vm::startCompress,
                icon = SvcsIcons.Play,
                enabled = vm.unreachableLimitMinBytes(s) == null,
            )
        }
    }
}

@Composable
internal fun SourceCard(s: CompressState, onChange: () -> Unit) {
    SvcsPanel(modifier = Modifier.fillMaxWidth(), contentPadding = 10.dp) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            VideoThumbnail(s.pickedUri, Modifier.size(width = 84.dp, height = 64.dp))
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(
                    s.pickedName ?: "Selected video",
                    style = MaterialTheme.typography.titleSmall,
                    color = SvcsTextBright,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                val line1 = buildList {
                    if (s.pickedSizeBytes >= 0) add(humanBytes(s.pickedSizeBytes))
                    if (s.durationMs > 0) add(clock(s.durationMs))
                }
                Text(line1.joinToString(" · "), style = MaterialTheme.typography.labelSmall, color = SvcsTextDim)
                if (s.sourceWidth > 0 && s.sourceHeight > 0) {
                    val shape = if (s.sourceHeight > s.sourceWidth) "PORTRAIT" else "LANDSCAPE"
                    Text("${s.sourceWidth}x${s.sourceHeight} · $shape", style = MaterialTheme.typography.labelSmall, color = SvcsTextDim)
                }
            }
            Text(
                "CHANGE",
                style = MaterialTheme.typography.labelSmall,
                color = SvcsAmber,
                modifier = Modifier
                    .clip(RoundedCornerShape(2.dp))
                    .clickable(role = androidx.compose.ui.semantics.Role.Button, onClickLabel = "Change video", onClick = onChange)
                    .padding(horizontal = 12.dp, vertical = 16.dp),
            )
        }
    }
}

@Composable
internal fun EstimatePanel(s: CompressState, vm: CompressViewModel) {
    val est = vm.estimatedBytes(s)
    val original = s.pickedSizeBytes
    val target = (s.mode as? CompressionMode.TargetSize)?.preset
    val alreadyUnder = target != null && original > 0 && original <= target.maxBytes

    // The source's own average bitrate. Asking the encoder for more than the
    // source already has buys no quality and may not shrink the file at all,
    // which is a far better warning than comparing against an estimate:
    // encoders treat the bitrate as a ceiling and usually land well under it
    // (8 MB on a 10 MB target in the Sep 22 field test).
    val sourceBps = if (original > 0 && s.durationMs > 0) original * 8.0 / (s.durationMs / 1000.0) else null
    val requestedBps = est?.let { it * 8.0 / (s.durationMs / 1000.0) }
    val wontShrink = target == null && sourceBps != null && requestedBps != null && requestedBps >= sourceBps * 0.9
    val minReachable = vm.unreachableLimitMinBytes(s)
    val warn = wontShrink || alreadyUnder || minReachable != null

    SvcsPanel(
        modifier = Modifier.fillMaxWidth(),
        accent = if (warn) SvcsOrange else SvcsTeal,
        contentPadding = 12.dp,
    ) {
        Text("ESTIMATED RESULT", style = MaterialTheme.typography.labelSmall, color = SvcsTextDim)
        Spacer(Modifier.height(4.dp))
        Row(verticalAlignment = Alignment.Bottom) {
            val headline = when {
                target != null -> "UNDER " + decimalMb(target.maxBytes)
                est != null -> "UP TO " + humanBytes(est)
                else -> "UNKNOWN LENGTH"
            }
            Text(headline, fontFamily = SvcsDisplay, fontSize = 34.sp, lineHeight = 34.sp, color = SvcsTextBright)
            val bound = target?.maxBytes ?: est
            if (bound != null && original > 0 && !warn) {
                val pct = savedPercent(original, bound)
                if (pct > 0) {
                    Spacer(Modifier.width(10.dp))
                    Text("-$pct%", fontFamily = SvcsDisplay, fontSize = 24.sp, color = SvcsGreen, modifier = Modifier.padding(bottom = 2.dp))
                    Spacer(Modifier.width(6.dp))
                    Text("OR MORE", style = MaterialTheme.typography.labelSmall, color = SvcsGreen, modifier = Modifier.padding(bottom = 6.dp))
                }
            }
        }
        val mbps = { bps: Double -> "%.1f Mbps".format(bps / 1_000_000) }
        val note = when {
            minReachable != null -> "This video is too long to fit under ${decimalMb(target!!.maxBytes)}. " +
                "The smallest size possible is about ${decimalMb(minReachable)}. Trim it or pick a bigger limit."
            alreadyUnder -> "This video is already under ${decimalMb(target!!.maxBytes)}. It will still shrink, but you may not need to."
            wontShrink -> "The original is only about ${mbps(sourceBps!!)}, and this preset allows ${mbps(requestedBps!!)}. " +
                "It may barely shrink. Try Low or a size limit."
            target != null -> "From ${humanBytes(original)}. Size limits leave a small safety margin."
            original > 0 -> "From ${humanBytes(original)}. Most videos come out well under this."
            else -> "Most videos come out well under this."
        }
        Text(note, style = MaterialTheme.typography.bodySmall, color = if (warn) SvcsOrange else SvcsTextDim)
    }
}

// RUNNING
