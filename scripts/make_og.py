"""Render site/og.html to site/assets/og.png, the picture shown when the site is shared.

Usage: python scripts/make_og.py [--number]

It serves site/ on a local port, opens og.html in headless Chrome at 1200x630 and saves a screenshot.
The card says "How late is your bus?" and is kept in git, so run this only after changing og.html.
--number draws the latest average on it instead (needs site/data/summary.json).
"""

from __future__ import annotations

import functools
import http.server
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
OUT = SITE / "assets" / "og.png"
CANDIDATES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)


def find_chrome() -> str:
    for name in (os.environ.get("CHROME"), *CANDIDATES):
        if name and (shutil.which(name) or Path(name).is_file()):
            return shutil.which(name) or name
    raise SystemExit("No Chrome found. Set CHROME to its path.")


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


def main(argv: list[str]) -> None:
    number = "--number" in argv
    handler = functools.partial(Quiet, directory=str(SITE))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/og.html" + ("?number=1" if number else "")
    with tempfile.TemporaryDirectory() as tmp:
        shot = Path(tmp) / "og.png"
        subprocess.run(
            [
                find_chrome(),
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                "--hide-scrollbars",
                "--force-device-scale-factor=1",
                "--window-size=1200,630",
                "--virtual-time-budget=8000",
                f"--user-data-dir={tmp}/profile",
                f"--screenshot={shot}",
                url,
            ],
            check=True,
            timeout=90,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if not shot.is_file() or shot.stat().st_size < 5000:
            raise SystemExit("Chrome did not produce a usable screenshot.")
        shutil.copyfile(shot, OUT)
    server.shutdown()
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main(sys.argv[1:])
