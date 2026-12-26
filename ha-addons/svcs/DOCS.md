# SVCS Dashboard

The SVCS web dashboard on your Home Assistant box.

1. Set a password (8 characters or more) in **Configuration**, then start.
2. Press **Open web UI**.
3. If you reach Home Assistant by a name other than `homeassistant.local`, add
   it to `allowed_hosts`.

Compressed video is written under `/share/svcs`. Frigate's recordings are
visible read-only under `/media/frigate`. To have them compressed
automatically, use the **SVCS Compressor for Frigate** add-on instead.

This runs compression on the processor only and is served over plain HTTP, so
keep it on your home network. Opening it inside the Home Assistant sidebar
(ingress) is not supported yet.
