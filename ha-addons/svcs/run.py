"""Start the SVCS dashboard from the Home Assistant add-on options."""

import json
import os
import sys

with open("/data/options.json", encoding="utf-8") as fh:
    options = json.load(fh)

password = options.get("password") or ""
if len(password) < 8:
    sys.exit("Set a password of at least 8 characters in the add-on Configuration tab.")

env = dict(os.environ)
env.update(
    SVCS_DASHBOARD_USER=options.get("username") or "operator",
    SVCS_DASHBOARD_PASSWORD=password,
    SVCS_ALLOWED_HOSTS=options.get("allowed_hosts") or "",
    # Settings, paired phones and the TLS key survive updates in /data.
    XDG_DATA_HOME="/data/state",
    XDG_CONFIG_HOME="/data/state/config",
    XDG_CACHE_HOME="/data/state/cache",
    # Compressed video goes where Samba and the file editor can reach it.
    HOME="/share/svcs",
)
os.makedirs("/share/svcs", exist_ok=True)
os.execve("/app/.venv/bin/python",
          ["python", "/app/run_gui.py", "--host", "0.0.0.0", "--http-on-network",
           "--no-browser", "--no-sync"], env)
