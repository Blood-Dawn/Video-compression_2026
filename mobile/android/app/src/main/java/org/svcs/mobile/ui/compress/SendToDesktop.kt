package org.svcs.mobile.ui.compress

import android.net.Uri
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import kotlinx.coroutines.launch
import org.svcs.mobile.data.TokenStore
import org.svcs.mobile.ui.components.SvcsIcons
import org.svcs.mobile.ui.components.SvcsSecondaryButton
import org.svcs.mobile.ui.theme.SvcsGreen
import org.svcs.mobile.ui.theme.SvcsOrange
import org.svcs.mobile.ui.theme.SvcsTextDim
import org.svcs.mobile.upload.UploadUpdate
import org.svcs.mobile.upload.WorkManagerServerUploads

/**
 * "Send to desktop" on the COMPRESS result: one tap uploads the compressed
 * clip to the paired SVCS desktop, which labels it with this phone's name.
 * Uses the same resumable upload as Server Mode's LIBRARY > UPLOAD, so a
 * dropped Wi-Fi connection resumes instead of starting over.
 *
 * Shown only when a desktop is paired.
 *
 * Author: Bloodawn (KheivenD), 2026-12-09.
 */
@Composable
fun SendToDesktop(output: Uri) {
    val context = LocalContext.current
    val uploads = remember { WorkManagerServerUploads(context) }
    var paired by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) {
        val store = TokenStore(context)
        paired = !store.serverUrl().isNullOrBlank() && !store.token().isNullOrBlank()
    }
    if (!paired) return

    val scope = rememberCoroutineScope()
    var started by remember(output) { mutableStateOf(false) }
    var error by remember(output) { mutableStateOf<String?>(null) }
    val updates = remember { uploads.updates() }
    val update by updates.collectAsState(initial = null)

    Column(Modifier.fillMaxWidth()) {
        val busy = started && update?.active == true
        SvcsSecondaryButton(
            when {
                busy && (update?.percent ?: -1) >= 0 -> "Sending to desktop... ${update?.percent}%"
                busy -> "Sending to desktop..."
                started && update?.phase == UploadUpdate.Phase.SUCCEEDED -> "Sent to desktop"
                else -> "Send to desktop"
            },
            icon = SvcsIcons.Server,
            modifier = Modifier.fillMaxWidth(),
            onClick = {
                if (busy) return@SvcsSecondaryButton
                error = null
                scope.launch {
                    val err = uploads.start(context.contentResolver, output)
                    if (err == null) started = true else error = err
                }
            },
        )
        val msg = error ?: if (started) when (update?.phase) {
            UploadUpdate.Phase.SUCCEEDED -> "On your desktop now. Look for it in LIBRARY under Phone uploads."
            UploadUpdate.Phase.FAILED, UploadUpdate.Phase.CANCELLED -> update?.message
            else -> null
        } else null
        msg?.let {
            Text(
                it,
                style = MaterialTheme.typography.bodySmall,
                color = when {
                    error != null -> SvcsOrange
                    update?.phase == UploadUpdate.Phase.SUCCEEDED -> SvcsGreen
                    update?.phase == UploadUpdate.Phase.FAILED -> SvcsOrange
                    else -> SvcsTextDim
                },
            )
        }
    }
}
