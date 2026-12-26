package org.svcs.mobile.ui.server.live

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.LifecycleEventObserver
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.datasource.HttpDataSource
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.hls.HlsMediaSource
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy
import androidx.media3.ui.PlayerView
import org.svcs.mobile.ui.theme.SvcsBorder
import org.svcs.mobile.ui.theme.SvcsTextDim

/**
 * The ExoPlayer surface.
 *
 * Two things here are load-bearing and were verified against the running
 * server rather than assumed:
 *
 *  1. OkHttpDataSource wrapping the app's own client. HLS fetches each .ts as
 *     a SEPARATE request, and a measured GET of a segment with no
 *     Authorization header returns 401. Reusing the client means the existing
 *     AuthInterceptor covers the playlist and every segment, with no header
 *     handling here to drift out of sync.
 *  2. HlsMediaSource explicitly, with the MIME type set. Left to inference,
 *     ExoPlayer guesses the container from the URL, and the query-string
 *     cache-buster the server appends to playlist URLs is exactly the kind of
 *     thing that breaks that guess.
 */
@Composable
internal fun LivePlayerSurface(url: String, vm: LiveViewModel) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current

    val player = remember(url) {
        val callFactory = vm.httpClient()
            ?: return@remember null
        val dataSourceFactory = OkHttpDataSource.Factory(callFactory)
        val mediaSourceFactory = HlsMediaSource.Factory(dataSourceFactory)
            // The playlist is confirmed live before we get here, but a live
            // stream still drops segments on a flaky Wi-Fi link. A slightly
            // more patient policy than the default rides that out instead of
            // ending playback on the first miss.
            .setLoadErrorHandlingPolicy(
                object : DefaultLoadErrorHandlingPolicy() {
                    override fun getMinimumLoadableRetryCount(dataType: Int): Int = 6
                },
            )
        ExoPlayer.Builder(context)
            .setMediaSourceFactory(mediaSourceFactory)
            .build()
            .apply {
                setMediaItem(
                    MediaItem.Builder()
                        .setUri(url)
                        .setMimeType(MimeTypes.APPLICATION_M3U8)
                        .build(),
                )
                playWhenReady = true
                val rejoin = LiveRejoin()
                addListener(object : Player.Listener {
                    override fun onPlayerError(e: PlaybackException) {
                        // Route it into the state machine. A local
                        // string kept a green STREAMING label over a
                        // dead picture, and printed an enum name the user
                        // cannot act on. A 401 here means the token was
                        // revoked mid-playback, which needs re-pairing, not
                        // a retry, so it has to be told apart from a normal
                        // network drop.
                        val http = (e.cause as? HttpDataSource
                            .InvalidResponseCodeException)?.responseCode
                        if (rejoin.allow(e.errorCode, http)) {
                            seekToDefaultPosition()
                            prepare()
                            return
                        }
                        vm.onPlaybackError(e.errorCodeName, isAuth = http == 401)
                    }
                })
                prepare()
            }
    }

    // Pause the instant the app is backgrounded, and release when this leaves
    // composition. The screen-level observer also tells the ViewModel to give
    // the stream back on ON_STOP, which drops the state out of Ready and takes
    // this composable with it; pausing here is what stops segment fetches in
    // the meantime, since a paused ExoPlayer still fills its buffer but a
    // running one would keep pulling video into a pocket.
    DisposableEffect(lifecycleOwner, player) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_STOP) player?.pause()
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
            player?.release()
        }
    }

    Box(
        Modifier
            .fillMaxWidth()
            .aspectRatio(16f / 9f)
            .background(androidx.compose.ui.graphics.Color.Black)
            .border(1.dp, SvcsBorder),
        contentAlignment = Alignment.Center,
    ) {
        if (player == null) {
            Text("No server connection.", color = SvcsTextDim,
                style = MaterialTheme.typography.bodyMedium)
        } else {
            AndroidView(
                modifier = Modifier.fillMaxSize(),
                factory = { ctx ->
                    PlayerView(ctx).apply {
                        this.player = player
                        useController = false
                        // Drop the last frame when the player resets so a
                        // stale picture of the camera does not linger.
                        setKeepContentOnPlayerReset(false)
                    }
                },
            )
        }
    }
}
