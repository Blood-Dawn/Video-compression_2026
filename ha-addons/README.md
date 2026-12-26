# SVCS add-ons for Home Assistant (experimental)

In Home Assistant: **Settings, Add-ons, Add-on store, ⋮, Repositories**, then
add `https://github.com/Blood-Dawn/Video-compression_2026`.

| Add-on | For |
| --- | --- |
| [SVCS Compressor for Frigate](svcs_compressor/DOCS.md) | A small archive of Frigate footage. No dashboard. Also runs under plain Docker. |
| [SVCS Dashboard](svcs/DOCS.md) | The full web dashboard. |

Both are built on your own machine when you install them, which takes several
minutes. Each Dockerfile pins the SVCS source it installs (`SVCS_REF`).
