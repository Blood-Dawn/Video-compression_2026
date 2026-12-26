# SVCS compressor for Frigate

Keeps a much smaller copy of your Frigate footage, so you can keep Frigate's
own retention short and still have the history. It has no dashboard.

It does nothing until you turn it on. After installing, set
`archive_recordings`, `archive_exports` or both in the Configuration tab, then
start it. It is separate from the [SVCS video search](../svcs/DOCS.md) app, and
you can run either one without the other.

## What it does

- **Recordings:** when an hour is over, it joins that camera's segments without
  re-encoding, compresses the hour with SVCS, and writes
  `/share/svcs/archive/<camera>/<date>/<camera>_<date>_<hour>.mp4` (UTC, like
  Frigate's folders).
- **Exports:** each export is compressed into `/share/svcs/archive/exports/`.
- If compressing does not make a file smaller, the original footage is kept as
  the archive copy.

Sub stream recordings (the `<camera>@sub` folders) are skipped. The dashboard
in the search app does not list these archive files.

Frigate's files are never changed: `/media` is mounted read-only. It also never
deletes its own archive, so clear out old folders yourself or keep an eye on the
disk. It stops working when free space drops below `min_free_gb`.

## Before you rely on it

- The result is **lossy**. The background is compressed very hard. Do not use it
  as your only copy of anything that may be evidence.
- Compression takes CPU time, on the processor only. On a small box (a
  Raspberry Pi, for example) it may not keep up with several cameras. Watch the
  log, and limit `cameras` if it falls behind.
- Each archive file may repeat a fraction of a second at its very start.
- Only hours still on disk are archived. Set Frigate to keep recordings for
  longer than the add-on needs to get through them.

## Options

| Option | Meaning |
| --- | --- |
| `archive_recordings` | Archive the hourly recordings. Off by default. |
| `archive_exports` | Archive exports. Off by default. |
| `preset` | `continuous_cctv` keeps every frame. `motion_event` keeps only frames with motion, so the file is shorter than the hour. |
| `cameras` | Camera names to archive. Empty means all. |
| `delay_minutes` | How long to wait after an hour ends. |
| `interval_minutes` | How often to look for new work. |
| `min_free_gb` | Stop while less than this is free. |

## Without Home Assistant

The same image runs under plain Docker next to Frigate, or over any folder of
video files (mount them as exports):

```sh
docker build -t svcs-compressor homeassistant/svcs_compressor
docker run -d --restart unless-stopped \
  -e SVCS_ARCHIVE_RECORDINGS=true -e SVCS_ARCHIVE_EXPORTS=true \
  -v /path/to/frigate/storage:/media/frigate:ro \
  -v /path/to/archive:/share/svcs/archive \
  svcs-compressor
```

Every option is also an environment variable, for example
`-e SVCS_PRESET=motion_event` or `-e SVCS_CAMERAS=front,yard`.
