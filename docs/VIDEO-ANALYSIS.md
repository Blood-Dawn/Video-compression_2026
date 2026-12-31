# Video analysis (Metrics tab)

Metrics > Video analysis measures one video file frame by frame. You can also
open it from a clip's details with **Full analysis**.

## While a video is compressing

The Metrics tab shows a **Compressing now** card for runs started from Home:
progress, speed, time left, output written so far, average output bitrate, an
estimate of the saving, CPU, motion regions, and the detail and movement in the
picture (one pair of source frames per second). It stays as **Last compression**
when the run ends. Auto-compress batches are not shown there.

## What it measures

| Measure | What it is | How SVCS gets it |
|---|---|---|
| Stream facts | codec, profile, level, pixel format, bit depth, color tags, audio | `ffprobe -show_streams -show_format` |
| Bitrate per second, peak, peak to average | how the bits are spread over time | coded size of each frame from `ffprobe -show_frames` |
| Keyframes, GOP length, I/P/B shares | seek speed and where the bits go | same pass |
| Bits per pixel | average bitrate / (width x height x fps) | derived |
| SI, TI | spatial and temporal information, ITU-T P.910 | Sobel and frame difference on 8-bit luma |
| Brightness, contrast, sharpness | per frame | same pass |
| Scene cuts, black and still stretches | timeline events | same pass |
| VMAF, PSNR, SSIM | quality against the original | `libvmaf`; FFmpeg `ssim` and `psnr` if the build has no libvmaf |

SI and TI are the P.910 maximum over time. They were checked against FFmpeg's
`siti` filter on a 720p clip (SI 156.47, TI 64.00 from both). FFmpeg's filter
is not used because it ran far slower than decoding.

## Reading the numbers

- About 6 VMAF points is one just-noticeable difference.
  [Netflix, discussed here](https://streaminglearningcenter.com/blogs/finding-the-just-noticeable-difference-with-netflix-vmaf.html)
- Apple's HLS guidance keeps the measured peak bitrate under 2 times the average.
  [Apple](https://developer.apple.com/documentation/http-live-streaming/hls-authoring-specification-for-apple-devices-appendixes)
- SI and TI are defined in [ITU-T P.910](https://www.itu.int/rec/T-REC-P.910).

## When quality is not compared

Frames are paired by position, so the two files need the same resolution and
frame count. Clips that keep only moving parts, and runs split into several
segments, show the reason in place of a score. Boxes drawn on the video, and a
background that a mode replaced on purpose, lower the scores.

SVCS links an output to its original only when the output came out smaller.
Otherwise type the original's path under "Choose the original yourself".

## Limits

- One video is analyzed at a time, and a run cannot be stopped part way.
- Encrypted clips must be decrypted first.
- Brightness and quality numbers assume SDR video.
