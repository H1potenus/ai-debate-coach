"""Paths and settings. Works both from source and inside a PyInstaller .exe."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

FROZEN = getattr(sys, "frozen", False)

if FROZEN:
    # Bundled read-only resources (frontend) live in the PyInstaller temp dir.
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    APP_DIR = Path(sys.executable).parent
    # Writable data goes to %LOCALAPPDATA% so the exe also works from read-only folders.
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AIDebateCoach"
else:
    RESOURCE_DIR = Path(__file__).resolve().parent.parent
    APP_DIR = RESOURCE_DIR
    DATA_DIR = RESOURCE_DIR / "data"

FRONTEND_DIR = RESOURCE_DIR / "frontend"
AUDIO_DIR = DATA_DIR / "audio"
TTS_DIR = DATA_DIR / "tts_cache"
DB_PATH = DATA_DIR / "sessions.db"
USER_ENV_PATH = DATA_DIR / ".env"  # where keys saved from the in-app Settings dialog go

for d in (DATA_DIR, AUDIO_DIR, TTS_DIR):
    d.mkdir(parents=True, exist_ok=True)

DEFAULT_MODEL = "gemini-2.5-flash"
DEFAULT_VOICE = "en-US-AndrewNeural"

VOICES = {
    "en-US-AndrewNeural": "Andrew (US, male)",
    "en-US-AvaNeural": "Ava (US, female)",
    "en-GB-RyanNeural": "Ryan (UK, male)",
    "en-GB-SoniaNeural": "Sonia (UK, female)",
    "en-AU-WilliamNeural": "William (AU, male)",
}


def load_env() -> None:
    """Load .env from the app folder first, then the user data folder (later wins)."""
    load_dotenv(APP_DIR / ".env", override=True)
    load_dotenv(USER_ENV_PATH, override=True)


def get_api_key() -> str:
    return os.environ.get("GEMINI_API_KEY", "").strip()


def get_model() -> str:
    return os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL


def save_user_env(api_key: str | None, model: str | None) -> None:
    values: dict[str, str] = {}
    if USER_ENV_PATH.exists():
        for line in USER_ENV_PATH.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip()
    if api_key is not None:
        # Tolerate common paste mistakes: quotes, spaces/newlines, a "GEMINI_API_KEY=" prefix.
        api_key = re.sub(r"\s+", "", api_key).strip("\"'")
        api_key = re.sub(r"^(GEMINI_API_KEY|GOOGLE_API_KEY)=", "", api_key).strip("\"'")
    if api_key:
        values["GEMINI_API_KEY"] = api_key
    if model is not None and model.strip():
        values["GEMINI_MODEL"] = model.strip()
    USER_ENV_PATH.write_text(
        "\n".join(f"{k}={v}" for k, v in values.items()) + "\n", encoding="utf-8"
    )
    for k, v in values.items():
        os.environ[k] = v


load_env()
