# Graphics card (GPU) use: what it speeds up

SVCS uses the graphics card automatically on 64-bit Windows through DirectML.
There is nothing to install or switch on. Set `SVCS_DEVICE=cpu` to turn it off.

## Measured on an RTX 5060 Ti (16 GB), 2026-12-26

Other programs were running on the PC during the tests, so read the times as
approximate. Clips were 20 seconds long.

### Compression, detection on the card compared with the processor

| Video | Mode 0 (default) | Mode 2 |
|---|---|---|
| 360x288 | 1.1x faster | 1.4x faster |
| 1280x720 | 1.4x faster | 1.6x faster |
| 1920x1080 | 2.2x faster | 2.2x faster |
| 3840x2160 | 1.2x faster | 1.3x faster |

These are medians of three or four runs. Output size was the same either way.
At 360p the gain is small, and at 4K the video encoder is the slow part.

### NVIDIA video encoder (`h264_nvenc`, `av1_nvenc`)

Keep the codec on `auto`. NVENC did not make runs faster. In Mode 0 its files
were 2 to 4 times larger (also higher VMAF, so this is not an equal-quality
comparison).

### AI features

| Feature | Processor | Graphics card |
|---|---|---|
| Object detector, per frame | 18 ms | 2.4 ms |
| Pose check, per frame | 64 ms | 7 ms |
| Real-ESRGAN General upscaling, per frame | 1.0 s | 0.13 s |
| Search detector (D-FINE), per frame | 2 to 3 s | 0.13 to 0.15 s |
| Search image reader (SigLIP), per picture | 0.12 to 0.24 s | 0.03 s |

Plate reading always runs on the processor. The PyTorch upscalers need an
NVIDIA card with CUDA or an Apple chip.

AMD and Intel cards go through the same DirectML path but were not tested.
