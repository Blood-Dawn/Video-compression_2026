SVCS 5.1 lets you fix Deep search boxes by hand, and makes search and motion detection quicker.

## New in 5.1
- **Video labeling.** Press Label video in Deep search, or Fix labels on a result. The editor starts from the boxes the scan found. You can add, move, resize, rename or remove them, or mark an object gone from a frame on. Frames between two changes are filled in.
- **Label export.** Export writes a zip with CVAT for video XML and COCO JSON. You can include a copy of the video and set a password to encrypt the file.
- **Quicker search.** With about 20,000 stored objects, a description search or Find similar took 0.37 to 0.49 seconds, down from 0.57 to 1.36.
- **Quicker motion detection.** For video 1280 wide or more, the motion step takes 0.45 times as long. On 7 test clips, the whole mode 2 compression was 9% faster with about the same output size, and 84.3% of moving people and vehicles stayed in high quality boxes, against 81.7% before.

## Known limits
- Videos scanned before 5.1 have no saved box positions. Scan them again to fill in the editor.
- Labels cannot be exported as YOLO files or drawn into a video.
- Quicker motion detection was not measured on night video 1280 wide or more.
- Search keeps about 6 KB in memory for each stored object (about 120 MB at 20,000).
- Scanning without a graphics card still takes longer than the video, so a camera that records all day will build a queue.
- On the phone, live view stops with a network error after an outage of about a minute.

## Downloads
| File | For |
| --- | --- |
| `SVCS-Setup-5.1.0.exe` | Windows 10 and 11 |
| `svcs-mobile-v5.1.0.apk` | Android 10 and newer, 64 bit phones |
| `svcs-mobile-v5.1.0-universal.apk` | Android, ARM and 64 bit x86 processors |
| `SVCS-5.1.0-macOS-arm64.zip` | Mac with Apple Silicon |
| `SHA256SUMS.txt` | Checksums for all of the above |

Deep search downloads the vehicle model from the 5.0.0 release, so it is not attached again here. Credit for that model and for the Brazilian plate model is in `models/dfine_vehicles/NOTICE.md` and `models/rodosol/NOTICE.md`.

**Windows** will show a SmartScreen warning because the installer is not code signed. Check the file against `SHA256SUMS.txt`, then choose More info and Run anyway.

**Mac:** install FFmpeg once with `brew install ffmpeg`, unzip, then right click SVCS and choose Open. The Mac build is not notarized and does not include the plate reader or AI sharpening models.

SVCS is licensed under AGPL-3.0.
