SVCS 4.1 runs the AI models on your graphics card, reads more license plates and keeps boxes out of your saved video.

## New in 4.1
- **Graphics card support.** On 64-bit Windows the AI models run on the GPU through DirectML, with no CUDA download. On an RTX 5060 Ti, 1080p compression was about 2x faster and the Deep search detector about 16x faster. If the card fails, SVCS falls back to the CPU. AMD and Intel cards have not been tested.
- **More plates read.** A larger plate detector and a newer reader. On 8,000 test pictures of Brazilian plates, exact reads went from 63% to 83%. US plates have not been measured. The larger detector is slower per frame.
- **Better Deep search.** It finds smaller and more distant objects and follows one person or car for longer. It returns more wrong matches than before, and scanning on a CPU is about 5 to 6 times slower.
- **Clean saved video.** Boxes are no longer drawn into clips by default. Press **Show boxes** in the player to see them.
- **Easier to use.** A Ctrl+K command menu, delete with Undo, working browser Back, and a smoother phone app.

## Fixes and security
- A paired phone can no longer reach files outside its media folders.
- Deep search reads 10-bit videos to the end.
- The local RTSP test server starts again, and reports an error when it cannot.
- A webhook alert the network dropped is sent again.
- Phone: live view rejoins after falling behind, uploads are not compressed twice, and on-phone compression no longer saves a bigger copy.

## Known limits
- Modes 1 and 2 leave out the first 120 frames of a file, or up to a tenth of a short one, while they learn the background. Some preset descriptions say every frame is kept.
- On the phone, live view stops with a network error after an outage of about a minute.

## Downloads
| File | For |
| --- | --- |
| `SVCS-Setup-4.1.0.exe` | Windows 10 and 11 |
| `svcs-mobile-v4.1.0.apk` | Android 10 and newer, 64 bit phones |
| `svcs-mobile-v4.1.0-universal.apk` | Android, ARM and 64 bit x86 processors |
| `SVCS-4.1.0-macOS-arm64.zip` | Mac with Apple Silicon |
| `SHA256SUMS.txt` | Checksums for all of the above |

**Windows** will show a SmartScreen warning because the installer is not code signed. Check the file against `SHA256SUMS.txt`, then choose More info and Run anyway.

**Mac:** install FFmpeg once with `brew install ffmpeg`, unzip, then right click SVCS and choose Open. The Mac build is not notarized and does not include the plate reader or AI sharpening models.

SVCS is licensed under AGPL-3.0.
