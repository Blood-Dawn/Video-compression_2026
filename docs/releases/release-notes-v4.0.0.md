SVCS 4.0 moves the focus from saving space to finding things in your footage.

## New in 4.0
- **Deep search.** A new tab that rescans a video frame by frame (two per second) to find a particular car or person, with color filters, text descriptions and "find similar".
- **Search by picture.** Type something like "white pickup truck with a ladder rack" and the Search tab ranks clips by what they look like.
- **Known vehicles.** Save a license plate with a name and SVCS recognizes it again.
- **Plate reader in the Windows installer.** Plate reads now report the reader's real confidence.
- **Pose check switch**, plus the two AI sharpening models that were missing.
- Modes 2 and 3 keep more moving objects, and mode 3 drops frames that contain no objects.
- Recent Jobs can be filtered and sorted.

Search models run on your own computer. They download once, only when you ask for them, and your footage is never uploaded.

## Changed
- When the dashboard is shared on your network, other devices now connect over HTTPS on port 5443. Plain HTTP on port 5000 answers only on the computer running SVCS.

## Fixes and security
- "Install update" no longer closes the app without installing anything.
- AI sharpening no longer writes old pixels into new frames.
- Android: fixed a crash when compressing on Android 14.
- A large security and correctness pass across the desktop app, the phone app and the build scripts. Model and FFmpeg downloads are checked against known hashes.

## Downloads
| File | For |
| --- | --- |
| `SVCS-Setup-4.0.0.exe` | Windows 10 and 11 |
| `svcs-mobile-v4.0.0.apk` | Android 10 and newer, 64 bit phones |
| `svcs-mobile-v4.0.0-universal.apk` | Android, 64 bit and 32 bit ARM, and x86_64 |
| `SVCS-4.0.0-macOS-arm64.zip` | Mac with Apple Silicon |
| `SHA256SUMS.txt` | Checksums for all of the above |

**Updating from 3.4:** if "Install update" closes the app and nothing happens, download the installer here and run it yourself. That bug is fixed from 4.0 on.

**Windows** will show a SmartScreen warning because the installer is not code signed. Check the file against `SHA256SUMS.txt`, then choose More info and Run anyway.

**Android:** this is the regular `org.svcs.mobile` app. The 3.4 showcase build used a separate package, so it stays installed next to 4.0 until you remove it.

**Mac:** install FFmpeg once with `brew install ffmpeg`, unzip, then right click SVCS and choose Open. The Mac build is not notarized and does not include the plate reader or AI sharpening models.

SVCS is licensed under AGPL-3.0.
