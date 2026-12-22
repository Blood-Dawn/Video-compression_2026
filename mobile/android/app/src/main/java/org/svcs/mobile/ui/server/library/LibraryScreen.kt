package org.svcs.mobile.ui.server.library

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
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
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import coil.request.CachePolicy
import org.svcs.mobile.net.LibraryItem
import org.svcs.mobile.ui.theme.SvcsAmber
import org.svcs.mobile.ui.theme.SvcsGreen
import org.svcs.mobile.ui.theme.SvcsRed
import org.svcs.mobile.ui.theme.SvcsTextDim
import org.svcs.mobile.ui.theme.SvcsYellow

/**
 * LIBRARY tab: a paginated grid of recorded clips (M2.1).
 *
 * Two decisions here are about privacy rather than looks:
 *
 *  * Thumbnails are memory-cached ONLY. Every one is a frame of a real place
 *    and often real people, so writing them into the app's disk cache would
 *    scatter surveillance stills across the phone's storage where nothing in
 *    this app manages their lifetime. Coil's disk cache is disabled per request
 *    below. The cost is re-fetching on process death, which is cheap because
 *    the SERVER caches them (measured: 93 ms cold, 6 ms warm).
 *
 * Author: Bloodawn (KheivenD), 2026-07-19 (M2.1).
 */
@Composable
fun LibraryScreen(vm: LibraryViewModel) {
    val state by vm.state.collectAsState()
    val gridState = rememberLazyGridState()
    val context = LocalContext.current

    // M4: tap-to-play. Local state rather than a nav library on purpose; the
    // player is the only pushed screen the app has.
    var playing by remember { mutableStateOf<LibraryItem?>(null) }

    // Mode picker for COMPRESS: the desktop's four modes, phone-sized. The
    // dialog names match the desktop preset cards so the two UIs teach each
    // other. mode1 is the highlighted default (H.264, plays anywhere).
    var compressTarget by remember { mutableStateOf<LibraryItem?>(null) }
    var showEncrypted by remember { mutableStateOf(false) }
    if (showEncrypted) {
        vm.apiClient()?.let { client ->
            EncryptedClipsDialog(client, state.folderPath) { showEncrypted = false }
        }
    }
    compressTarget?.let { target ->
        CompressModeDialog(
            clipName = target.displayName(),
            onPick = { mode ->
                compressTarget = null
                vm.compress(target, mode)
            },
            onDismiss = { compressTarget = null },
        )
    }
    playing?.let { item ->
        val url = vm.fileUrl(item)
        if (url != null) {
            PlayerScreen(
                url = url,
                title = item.displayName(),
                httpClient = vm.httpClient(),
                onClose = { playing = null },
            )
            return
        }
    }

    // 0.8.0: per-video metrics dialog. The metrics that matter for a
    // compression tool: codec, resolution, fps, duration, size, and where a
    // compressed clip came from.
    state.metaFor?.let { item ->
        AlertDialog(
            onDismissRequest = vm::dismissMeta,
            confirmButton = {},
            dismissButton = {
                TextButton(onClick = vm::dismissMeta) {
                    Text("CLOSE")
                }
            },
            title = { Text(item.displayName(),
                style = MaterialTheme.typography.titleSmall, maxLines = 1) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    val badge = if (item.isCompressed) "COMPRESSED OUTPUT"
                        else if (item.compressed) "ORIGINAL (has a compressed copy)"
                        else "ORIGINAL"
                    Text(badge, style = MaterialTheme.typography.labelSmall,
                        color = if (item.isCompressed) SvcsGreen else SvcsAmber)
                    item.source?.let {
                        Text("Compressed from: " + it.substringAfterLast('\\')
                            .substringAfterLast('/'),
                            style = MaterialTheme.typography.bodyMedium,
                            color = SvcsTextDim)
                    }
                    val m = state.meta
                    when {
                        state.metaError != null -> Text(state.metaError!!,
                            style = MaterialTheme.typography.bodyMedium, color = SvcsRed)
                        m == null -> Text("Reading metrics...",
                            style = MaterialTheme.typography.bodyMedium,
                            color = SvcsTextDim)
                        else -> {
                            MetaRow("Size", item.humanSize())
                            MetaRow("Codec", m.codec.ifBlank { "?" }
                                .uppercase() + if (m.codec == "av1")
                                    " (needs an AV1 decoder to play here)" else "")
                            MetaRow("Resolution",
                                if (m.width.isNotBlank()) "${m.width} x ${m.height}" else "?")
                            MetaRow("Frame rate", m.humanFps())
                            MetaRow("Duration", m.humanDuration())
                        }
                    }
                }
            },
        )
    }

    // Coil MUST be handed the app's authenticated OkHttp client. Its default
    // client has no Authorization header, so every thumbnail 401s and the grid
    // silently renders empty tiles with no error anywhere. Verified on device:
    // before this, the server's thumbnail cache stayed empty while the phone
    // scrolled a full page of clips.
    val imageLoader = remember(vm.httpClient()) {
        val builder = coil.ImageLoader.Builder(context)
            // Never write surveillance frames to the phone's disk. Memory only.
            .diskCachePolicy(CachePolicy.DISABLED)
        vm.httpClient()?.let { builder.okHttpClient(it) }
        builder.build()
    }

    LaunchedEffect(Unit) { vm.loadFirstPageIfNeeded() }

    // Infinite scroll: ask for the next page when the tail comes into view.
    // Cheap on the server since M2.1a caches the folder walk, so page N costs
    // ~5 ms instead of re-walking the tree.
    LaunchedEffect(gridState) {
        snapshotFlow {
            val last = gridState.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: 0
            val total = gridState.layoutInfo.totalItemsCount
            total > 0 && last >= total - 6
        }.collect { nearEnd -> if (nearEnd) vm.loadNextPage() }
    }

    Column(Modifier.fillMaxSize().padding(horizontal = 12.dp)) {
        Text("LIBRARY", style = MaterialTheme.typography.labelSmall, color = SvcsAmber,
            modifier = Modifier.padding(top = 12.dp, bottom = 2.dp))

        val subtitle = when {
            state.error != null -> state.error!!
            state.total > 0 -> "${state.items.size} of ${state.total} clips"
            state.loading -> "Loading..."
            else -> "No clips found"
        }
        Text(subtitle, style = MaterialTheme.typography.bodyMedium,
            color = if (state.error != null) SvcsRed else SvcsTextDim)

        // The desktop library's Originals | Compressed | All views (M4).
        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            modifier = Modifier.padding(top = 6.dp)
                .horizontalScroll(rememberScrollState()),
        ) {
            KindChip("ALL", state.kind == "all") { vm.setKind("all") }
            KindChip("ORIGINALS", state.kind == "original") { vm.setKind("original") }
            KindChip("COMPRESSED", state.kind == "compressed") { vm.setKind("compressed") }
            KindChip("OUTPUTS", false) { vm.showOutputs() }
            KindChip("ENCRYPTED", false) { showEncrypted = true }
            KindChip("REFRESH", false) { vm.refresh() }
            // R6 Track B: pick a gallery video, upload resumably, compress.
            val picker = rememberLauncherForActivityResult(
                ActivityResultContracts.GetContent(),
            ) { uri -> if (uri != null) vm.uploadFromPhone(context.contentResolver, uri) }
            KindChip("UPLOAD", false) { picker.launch("video/*") }
        }

        // Outcome of the last compress action ("started", "server busy", ...).
        state.actionMessage?.let {
            Text(it, style = MaterialTheme.typography.bodyMedium,
                color = SvcsGreen, modifier = Modifier.padding(top = 6.dp))
        }

        // The server caps a listing at 5000 files. Say so rather than let an
        // operator believe they have scrolled past everything they recorded.
        if (state.truncated) {
            Text(
                "This folder holds more than the server will list at once. " +
                    "Narrow to a camera subfolder to see the rest.",
                style = MaterialTheme.typography.bodyMedium,
                color = SvcsYellow,
                modifier = Modifier.padding(top = 6.dp),
            )
        }

        if (state.items.isEmpty() && state.loading) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator()
            }
            return@Column
        }

        LazyVerticalGrid(
            columns = GridCells.Adaptive(minSize = 150.dp),
            state = gridState,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            modifier = Modifier.fillMaxSize().padding(top = 10.dp),
        ) {
            items(state.items, key = { it.path }) { item ->
                ClipTile(
                    item = item,
                    thumbUrl = vm.thumbUrl(item),
                    imageLoader = imageLoader,
                    compressEnabled = !state.compressing,
                    onPlay = { playing = item },
                    onCompress = { compressTarget = item },
                    onInfo = { vm.showMeta(item) },
                )
            }
        }
    }
}
