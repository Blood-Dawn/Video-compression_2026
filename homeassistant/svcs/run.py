"""Turn the app's options into SVCS settings and start the dashboard."""

import json
import os
import sys

OPTIONS = "/data/options.json"
OUTPUT_DIR = "/media/svcs"


def environment(options: dict) -> dict:
    """The environment variables SVCS reads, from the app's options."""
    def text(name: str) -> str:
        value = options.get(name)
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, list):
            return ",".join(str(item) for item in value)
        return "" if value is None else str(value)

    env = {
        "SVCS_DASHBOARD_USER": text("username"),
        "SVCS_DASHBOARD_PASSWORD": text("password"),
        "SVCS_ALLOWED_HOSTS": text("allowed_hosts"),
        "SVCS_OUTPUT_DIR": OUTPUT_DIR,
        "SVCS_AUTO_INDEX": "1",     # searching the footage is what the app is for
        "SVCS_FRIGATE_EXPORTS": text("include_exports"),
        "SVCS_FRIGATE_DOWNLOAD_MODELS": text("download_search_models"),
    }
    for name in ("url", "user", "password", "verify_tls"):
        env[f"SVCS_FRIGATE_{name.upper()}"] = text(f"frigate_{name}")
    for name in ("cameras", "labels", "backfill_hours", "keep_days", "compress",
                 "compress_hours"):
        env[f"SVCS_FRIGATE_{name.upper()}"] = text(name)
    return env


def main() -> None:
    with open(OPTIONS, encoding="utf-8") as fh:
        options = json.load(fh)
    if not options.get("password"):
        sys.exit("Set a dashboard password in the app's configuration, then start it again.")
    os.environ.update(environment(options))
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    os.chdir("/app")
    os.execv(sys.executable, [sys.executable, "run_gui.py", "--host", "0.0.0.0",
                              "--http-on-network", "--no-browser", "--no-sync"])


if __name__ == "__main__":
    main()
