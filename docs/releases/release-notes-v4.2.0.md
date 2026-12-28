SVCS 4.2 opens in its own window, keeps more of what happened in your video, and can scan new recordings for search by itself.

## New in 4.2
- **Its own window.** On Windows, SVCS now opens in an app window instead of your browser. It asks before closing while a job is running. Start it with `--browser` for the old way.
- **Stopped cars stay in the picture.** Modes 2 and 3 keep holding a person or vehicle that has stopped or that motion missed for a moment. On two traffic clips in mode 2, vehicles were covered 95% and 98% of the time, up from 68% and 93%.
- **Shaky and moving cameras.** A wobbling camera no longer turns every edge into motion, and a pan or knock keeps whole frames until the new view settles.
- **The opening seconds are kept.** Modes 1 to 3 no longer leave out the first frames while they learn the background.
- **Search.** New recordings are scanned on their own. Search finds parked vehicles, and you can search with a picture of your own.
- **Clearer choices.** The Advanced view is redesigned, each codec says what it is good for, and every new clip records its mode, codec and quality.
- **Easier to follow.** File names include the mode, the library counts one original per video, and jobs show when the graphics card did the work.
- **Installer.** It says when it is updating an existing install and keeps your settings and videos.
- **Home Assistant.** Add-ons for people who use Frigate.

## Fixes
- Burned-in captions and signs are left out of plate reads.
- The local RTSP test server connects on Windows.
- A run that made a file larger than the source now says so.

## Known limits
- Keeping the opening seconds and stopped objects can make files larger in modes 1 to 3. On the two traffic clips above, mode 2 files were 20% and 43% larger and the jobs took 22% to 30% longer on a processor without a graphics card.
- Automatic scanning is slow without a graphics card (about 3 to 6 times the length of the video), so a camera that records all day will build a queue.
- Clips compressed before 4.2 have no mode in their name and may need compressing again for parked vehicle search.
- On the phone, live view stops with a network error after an outage of about a minute.

## Downloads
| File | For |
| --- | --- |
| `SVCS-Setup-4.2.0.exe` | Windows 10 and 11 |
| `svcs-mobile-v4.2.0.apk` | Android 10 and newer, 64 bit phones |
| `svcs-mobile-v4.2.0-universal.apk` | Android, ARM and 64 bit x86 processors |
| `SVCS-4.2.0-macOS-arm64.zip` | Mac with Apple Silicon |
| `SHA256SUMS.txt` | Checksums for all of the above |

**Windows** will show a SmartScreen warning because the installer is not code signed. Check the file against `SHA256SUMS.txt`, then choose More info and Run anyway.

**Mac:** install FFmpeg once with `brew install ffmpeg`, unzip, then right click SVCS and choose Open. The Mac build is not notarized and does not include the plate reader or AI sharpening models.

SVCS is licensed under AGPL-3.0.
