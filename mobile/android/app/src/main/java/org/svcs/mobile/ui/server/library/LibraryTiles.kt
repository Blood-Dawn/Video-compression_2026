package org.svcs.mobile.ui.server.library

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.painter.BitmapPainter
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import org.svcs.mobile.ui.components.BlurHash
import org.svcs.mobile.ui.theme.SvcsSurface3
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import coil.compose.AsyncImage
import coil.request.CachePolicy
import coil.request.ImageRequest
import org.svcs.mobile.net.LibraryItem
import org.svcs.mobile.net.isPlayable
import org.svcs.mobile.ui.theme.SvcsAmber
import org.svcs.mobile.ui.theme.SvcsBorder
import org.svcs.mobile.ui.theme.SvcsBorderCtl
import org.svcs.mobile.ui.theme.SvcsGreen
import org.svcs.mobile.ui.theme.SvcsSurface2
import org.svcs.mobile.ui.theme.SvcsTextDim
import androidx.compose.foundation.selection.selectable
import androidx.compose.material3.minimumInteractiveComponentSize

// The filter chip and clip tile of the library grid.

/** One filter chip. Text-only to match the app's flat design tokens. */
@Composable
internal fun KindChip(label: String, selected: Boolean, onClick: () -> Unit) {
    Text(
        label,
        style = MaterialTheme.typography.labelSmall,
        color = if (selected) SvcsAmber else SvcsTextDim,
        modifier = Modifier
            .selectable(selected = selected, role = Role.RadioButton, onClick = onClick)
            .minimumInteractiveComponentSize()
            .border(1.dp, if (selected) SvcsAmber else SvcsBorderCtl, RoundedCornerShape(2.dp))
            .padding(horizontal = 10.dp, vertical = 6.dp),
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun ClipTile(
    item: LibraryItem,
    thumbUrl: String?,
    imageLoader: coil.ImageLoader,
    compressEnabled: Boolean = true,
    onPlay: () -> Unit = {},
    onCompress: () -> Unit = {},
    onInfo: () -> Unit = {},
) {
    // Vendor originals Android cannot demux stay thumbnail-only (M4 scope
    // decision); everything else opens the in-app player on tap.
    val playable = item.isPlayable()
    Column(
        Modifier
            .fillMaxWidth()
            .border(1.dp, SvcsBorder, RoundedCornerShape(2.dp))
            .background(SvcsSurface2)
            .clickable(enabled = playable, role = Role.Button, onClickLabel = "Play video", onClick = onPlay),
    ) {
        Box(
            Modifier
                .fillMaxWidth()
                .aspectRatio(16f / 9f)
                .clip(RoundedCornerShape(topStart = 2.dp, topEnd = 2.dp)),
            contentAlignment = Alignment.Center,
        ) {
            if (thumbUrl != null) {
                val blur = remember(item.blurhash) {
                    item.blurhash?.let { BlurHash.bitmap(it) }?.let { BitmapPainter(it.asImageBitmap()) }
                }
                AsyncImage(
                    placeholder = blur,
                    imageLoader = imageLoader,
                    model = ImageRequest.Builder(LocalContext.current)
                        .data(thumbUrl)
                        // Memory only. See the class note: these are frames of
                        // real people and must not be written to phone storage.
                        .diskCachePolicy(CachePolicy.DISABLED)
                        .memoryCachePolicy(CachePolicy.ENABLED)
                        .crossfade(true)
                        .build(),
                    contentDescription = item.displayName(),
                    contentScale = ContentScale.Crop,
                    modifier = Modifier.fillMaxSize(),
                )
            } else {
                Text("NO PREVIEW", style = MaterialTheme.typography.labelSmall,
                    color = SvcsTextDim)
            }
        }
        Column(Modifier.padding(8.dp)) {
            Text(
                item.displayName(),
                style = MaterialTheme.typography.bodyMedium,
                maxLines = 1,
            )
            val badge = if (item.isCompressed) "COMPRESSED"
                        else if (item.compressed) "HAS COMPRESSED" else "ORIGINAL"
            Text(
                "${item.humanSize()}  $badge",
                style = MaterialTheme.typography.labelSmall,
                color = if (item.isCompressed) SvcsGreen else SvcsTextDim,
                maxLines = 1,
            )
            item.folderLabel()?.let {
                Text(it, style = MaterialTheme.typography.labelSmall,
                    color = SvcsTextDim, maxLines = 1)
            }
            // Wraps a whole action to the next line on narrow tiles instead of
            // breaking its label apart.
            FlowRow(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                if (playable) {
                    Text("PLAY", style = MaterialTheme.typography.labelSmall,
                        color = SvcsAmber,
                        modifier = Modifier.clickable(role = Role.Button, onClick = onPlay)
                            .minimumInteractiveComponentSize()
                            .padding(top = 6.dp))
                }
                // Compress an original that has no verified compressed copy
                // yet. Runs on the SERVER (M4: server-side path, zero phone
                // bytes); progress shows on HOME like a desktop-started job.
                if (!item.isCompressed && !item.compressed) {
                    // Opens the mode picker; the job starts with the chosen mode.
                    Text("COMPRESS", style = MaterialTheme.typography.labelSmall,
                        color = if (compressEnabled) SvcsGreen else SvcsTextDim,
                        modifier = Modifier.clickable(enabled = compressEnabled,
                            role = Role.Button,
                            onClick = onCompress).minimumInteractiveComponentSize().padding(top = 6.dp))
                }
                // 0.8.0: per-video metrics (codec, resolution, fps, duration).
                Text("INFO", style = MaterialTheme.typography.labelSmall,
                    color = SvcsTextDim,
                    modifier = Modifier.clickable(role = Role.Button, onClick = onInfo)
                        .minimumInteractiveComponentSize()
                        .padding(top = 6.dp))
            }
        }
    }
}

/** Grey tiles in the shape of the grid, shown while the first page loads. */
@Composable
internal fun SkeletonGrid() {
    val pulse by rememberInfiniteTransition(label = "skeleton").animateFloat(
        initialValue = 0.45f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(700), RepeatMode.Reverse),
        label = "skeleton alpha",
    )
    LazyVerticalGrid(
        columns = GridCells.Adaptive(minSize = 150.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
        userScrollEnabled = false,
        modifier = Modifier.fillMaxSize().padding(top = 10.dp)
            .clearAndSetSemantics { contentDescription = "Loading clips" },
    ) {
        items(8) {
            Column(Modifier.graphicsLayer { alpha = pulse }.background(SvcsSurface2)) {
                Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f).background(SvcsSurface3))
                Box(Modifier.padding(8.dp).fillMaxWidth().height(12.dp).background(SvcsSurface3))
                Box(Modifier.padding(start = 8.dp, bottom = 8.dp).width(70.dp).height(10.dp).background(SvcsSurface3))
            }
        }
    }
}
