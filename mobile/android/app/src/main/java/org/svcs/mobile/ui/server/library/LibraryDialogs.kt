package org.svcs.mobile.ui.server.library

import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import org.svcs.mobile.ui.theme.SvcsAmber
import org.svcs.mobile.ui.theme.SvcsBorder
import org.svcs.mobile.ui.theme.SvcsGreen
import org.svcs.mobile.ui.theme.SvcsTextDim

// Dialogs used by the library screen.

/**
 * The compression-mode picker (mirrors the desktop preset cards).
 *
 * Mode facts stay honest: mode0/1 encode H.264 and preview on any phone;
 * mode2/3 encode AV1, smallest files, and need an AV1-capable device to
 * preview in-app. Author: Bloodawn (KheivenD), 2026-08-16 (mode picker).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun CompressModeDialog(
    clipName: String,
    onPick: (String) -> Unit,
    onDismiss: () -> Unit,
) {
    val modes = listOf(
        Triple("mode0", "MODE 0 - LIVE SURVEILLANCE",
            "Full 24/7 recording, every frame kept. H.264, plays anywhere."),
        Triple("mode1", "MODE 1 - EVENT RECORDING",
            "Saves only when motion is detected. H.264, plays anywhere. Default."),
        Triple("mode2", "MODE 2 - SMART COMPRESS",
            "Full background plus high-detail patches on moving objects. AV1, max savings."),
        Triple("mode3", "MODE 3 - OBJECT ONLY",
            "Records only the detected objects. AV1, smallest file size."),
    )
    // A bottom sheet: swipe it down, tap outside or press back to dismiss, and
    // a drag can catch it while it is still moving.
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text("Compress on server", style = MaterialTheme.typography.titleMedium)
            Text(clipName, style = MaterialTheme.typography.labelSmall,
                color = SvcsTextDim, maxLines = 1)
            modes.forEach { (mode, title, blurb) ->
                Column(
                    Modifier
                        .fillMaxWidth()
                        .border(1.dp, if (mode == "mode1") SvcsAmber else SvcsBorder,
                            RoundedCornerShape(2.dp))
                        .clickable { onPick(mode) }
                        .padding(10.dp),
                ) {
                    Text(title, style = MaterialTheme.typography.labelSmall,
                        color = if (mode == "mode1") SvcsAmber else SvcsGreen)
                    Text(blurb, style = MaterialTheme.typography.bodyMedium,
                        color = SvcsTextDim)
                }
            }
        }
    }
}

@Composable
internal fun MetaRow(label: String, value: String) {
    Row {
        Text(label, style = MaterialTheme.typography.labelSmall,
            color = SvcsTextDim, modifier = Modifier.padding(end = 8.dp))
        Text(value, style = MaterialTheme.typography.bodyMedium)
    }
}
