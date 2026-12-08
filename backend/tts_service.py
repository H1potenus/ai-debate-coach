"""Text-to-speech with edge-tts (free Microsoft neural voices), cached on disk."""
from __future__ import annotations

import asyncio
import hashlib
import re
from pathlib import Path

import edge_tts

from .config import DEFAULT_VOICE, TTS_DIR, VOICES

_locks: dict[str, asyncio.Lock] = {}
_RATE_RE = re.compile(r"^[+-]\d{1,2}%$")


def _clean(text: str) -> str:
    # Strip markdown symbols so the voice doesn't read "asterisk".
    text = re.sub(r"[*_#`>|]", "", text)
    return re.sub(r"\s+", " ", text).strip()


async def synthesize(text: str, voice: str | None = None, rate: str = "+0%") -> Path:
    """Return the path of an MP3 for this text, generating it if not cached."""
    voice = voice if voice in VOICES else DEFAULT_VOICE
    rate = rate if _RATE_RE.match(rate or "") else "+0%"
    text = _clean(text)[:5000]
    if not text:
        raise ValueError("Nothing to speak.")

    key = hashlib.sha256(f"{voice}|{rate}|{text}".encode("utf-8")).hexdigest()[:32]
    path = TTS_DIR / f"{key}.mp3"
    if path.exists() and path.stat().st_size > 0:
        return path

    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        if not (path.exists() and path.stat().st_size > 0):
            tmp = path.with_suffix(".part")
            await edge_tts.Communicate(text, voice, rate=rate).save(str(tmp))
            tmp.replace(path)
    _locks.pop(key, None)
    return path
