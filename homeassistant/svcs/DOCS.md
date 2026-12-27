# SVCS video search for Home Assistant and Frigate

SVCS copies the clips Frigate flags, then lets you search them for a kind of
object, a color, or a description such as "person with a backpack". Everything
runs on your machine. Matches are suggestions to check against the video, not
identifications.

## Install

1. In Home Assistant open Settings, Apps, App store, then the menu, Repositories.
2. Add `https://github.com/Blood-Dawn/Video-compression_2026`.
3. Install **SVCS video search**. The first build takes several minutes.
4. On the Configuration tab set a dashboard password, then start the app.
5. Open the web UI and go to Deep search.

The first start downloads the search models, which needs internet once. Each
clip is scanned on its own after it arrives. Without a graphics card a scan
takes several times as long as the clip, so a busy camera builds up a queue.
In one test on a busy desktop limited to 4 cores, a 20 second clip took about
2 minutes. Limit **Cameras** or **Objects** if the queue keeps growing. A clip
arrives only after Frigate closes its review item, so someone who stays in view
delays it.

## Frigate

Frigate has to be running with recording and review turned on. With the Frigate
app on the same Home Assistant, the default address works. The Beta and Full
Access variants have other names, such as `http://ccab4aaf-frigate-fa:5000`.

For Frigate on another machine use `https://ADDRESS:8971` with a Frigate user. A
viewer account is enough. Frigate's certificate is self-signed unless you
replaced it, so you may need to turn off the certificate check. Without that
check, another device on your network could pose as Frigate and read the
password. Keep Frigate's port 5000 off your network: it has no login.

## What it stores

Copies go to `media/svcs/frigate/`, one folder per camera, and are deleted after
**Keep copies (days)**. SVCS never changes or deletes anything of Frigate's.

The first time, only footage inside **Look back (hours)** comes over. Exports you
make after that are all copied, however old their footage is.

## Compression

To keep a smaller archive of Frigate's own recordings as well, see the separate
[SVCS compressor for Frigate](../svcs_compressor/DOCS.md) app.

Off by default. When on, SVCS re-encodes its own copy after it has been scanned
for search and keeps the result only if it is smaller. Cameras that already
record H.265, or at a low bitrate, may save nothing: in testing a 3 Mbps H.264
clip did not shrink and was left as it was, while a 12 Mbps one shrank by more
than half. It works the processor hard (about five seconds per second of 720p
video on a four core cloud machine), so set the hours to a quiet time. Home Assistant apps cannot use an NVIDIA card.

## Limits

* The dashboard opens on its own port (8585), not inside the Home Assistant
  sidebar.
* It serves plain HTTP on your network. Do not forward the port to the internet.
* License plates are not read in this version.
* Small or far away people are the search's weak spot.

## Without Home Assistant

The same import runs in the Docker image at the repository root. Set
`SVCS_FRIGATE_URL` (and the other `SVCS_FRIGATE_*` variables in
`surveillance/server/services/frigate_bridge.py`) in `docker-compose.yml`. Leave
automatic indexing on, or nothing is scanned or compressed.
