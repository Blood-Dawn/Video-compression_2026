SVCS 5.0 looks and works like a desktop app, shows what is happening while a video compresses, and can measure any video in detail.

## New in 5.0
- **Desktop layout.** Sections sit in a pane on the left with an icon and a name. The window reopens where you left it, and the title bar follows light or dark.
- **Live numbers.** The Metrics tab follows a compression started from Home: progress, speed, time left, output size and estimated saving.
- **Video analysis.** In Metrics, measure one video: bitrate over time, keyframes, detail and movement, scene cuts, and VMAF, PSNR and SSIM against the original. Export it as CSV or JSON.
- **Dev tab.** Turn it on to see the terminal output and where the log files are.
- **Cleaner search results.** Deep search leaves out weak matches. A button shows them if you want them.
- **Faster scans without a graphics card.** Deep search scans ran 1.4 to 2.8 times faster on four test clips, measured without the new vehicle model.
- **More far away vehicles.** Deep search can download a vehicle model trained for fixed cameras (79 MB). On 24 city pictures it found 83% of vehicles, against 66% before, and 82% of what it marked was right, against 86% before. People results are unchanged. Scans take about twice as long with it.
- **Plate reader choice.** In Tools, Plate reader, pick General (the default) or Brazilian plates. The Brazilian model read 94% of 8,000 toll camera pictures from RodoSol-ALPR, against 83% for General. It reads United States plates worse (75% against 87% on 222 pictures), so keep General for those.

## Known limits
- Scanning without a graphics card still takes longer than the video, so a camera that records all day will build a queue.
- Live numbers cover runs started from Home, not auto compress batches.
- Video analysis runs one video at a time and cannot be stopped part way.
- On the phone, live view stops with a network error after an outage of about a minute.

## Downloads
| File | For |
| --- | --- |
| `SVCS-Setup-5.0.0.exe` | Windows 10 and 11 |
| `svcs-mobile-v5.0.0.apk` | Android 10 and newer, 64 bit phones |
| `svcs-mobile-v5.0.0-universal.apk` | Android, ARM and 64 bit x86 processors |
| `SVCS-5.0.0-macOS-arm64.zip` | Mac with Apple Silicon |
| `dfine_m_virat_vehicles.onnx` | The vehicle model. Deep search downloads it for you. |
| `SHA256SUMS.txt` | Checksums for all of the above |

**Windows** will show a SmartScreen warning because the installer is not code signed. Check the file against `SHA256SUMS.txt`, then choose More info and Run anyway.

**Mac:** install FFmpeg once with `brew install ffmpeg`, unzip, then right click SVCS and choose Open. The Mac build is not notarized and does not include the plate reader or AI sharpening models.

## Credit
The vehicle model is D-FINE-M (Apache 2.0) trained further by this project on the VIRAT Video Dataset (Kitware), COCO 2017 (annotations CC BY 4.0; photos under CC BY, CC BY-SA or with no known restrictions), and footage from MEVA, Humyn Labs, the Iowa Department of Transportation and Fintraffic digitraffic.fi (all CC BY 4.0). Details are in `models/dfine_vehicles/NOTICE.md`.

The Brazilian plate model was trained on RodoSol-ALPR: R. Laroca, E. V. Cardoso, D. R. Lucio, V. Estevam and D. Menotti, "On the Cross-dataset Generalization in License Plate Recognition", VISAPP 2022, https://doi.org/10.5220/0010846800003124. It is shared with permission, with credit, for non-commercial use only. The AGPL licence does not cover it.

SVCS is licensed under AGPL-3.0.
