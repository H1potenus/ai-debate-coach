"""Desktop launcher: starts the local server and opens the app in your browser.

This is the entry point used for the .exe. From source you can also run:
    uvicorn backend.main:app --reload
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

PREFERRED_PORT = int(os.environ.get("DEBATE_COACH_PORT", "8765"))


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as r:
            return r.status == 200
    except Exception:
        return False


def _pick_port() -> int:
    if _port_free(PREFERRED_PORT):
        return PREFERRED_PORT
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _open_when_ready(url: str) -> None:
    for _ in range(100):
        try:
            urllib.request.urlopen(url + "api/health", timeout=1)
            break
        except Exception:
            time.sleep(0.15)
    webbrowser.open(url)


def main() -> None:
    if _already_running(PREFERRED_PORT):
        print("AI Debate Coach is already running - opening it in your browser.")
        webbrowser.open(f"http://127.0.0.1:{PREFERRED_PORT}/")
        time.sleep(2)
        return

    import uvicorn

    from backend.main import app
    from backend.config import DATA_DIR

    port = _pick_port()
    url = f"http://127.0.0.1:{port}/"
    print("=" * 60)
    print("  AI Debate Partner & Pronunciation Coach")
    print(f"  Running at {url}")
    print(f"  Your data:  {DATA_DIR}")
    print("  Keep this window open while you practise. Close it to quit.")
    print("=" * 60)
    if "--no-browser" not in sys.argv:
        threading.Thread(target=_open_when_ready, args=(url,), daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
