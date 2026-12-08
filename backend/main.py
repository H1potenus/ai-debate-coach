"""FastAPI app: API + static frontend."""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import ai_coach, storage, tts_service
from .config import (
    AUDIO_DIR, DATA_DIR, DEFAULT_VOICE, FRONTEND_DIR, TTS_DIR, VOICES,
    get_api_key, get_model, save_user_env,
)

MAX_UPLOAD = 100 * 1024 * 1024
MIME_BY_EXT = {
    ".wav": "audio/wav",
    ".mp3": "audio/mp3",
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".webm": "audio/webm",
}

app = FastAPI(title="AI Debate Partner & Pronunciation Coach")
storage.init_db()


@app.exception_handler(ai_coach.CoachError)
async def _coach_error(_, exc: ai_coach.CoachError):
    return JSONResponse(status_code=502, content={"detail": str(exc)})


def _session_or_404(sid: str) -> dict[str, Any]:
    s = storage.get_session(sid)
    if not s:
        raise HTTPException(404, "Session not found.")
    return s


# ------------------------------------------------------------------ settings
class ConfigIn(BaseModel):
    api_key: str | None = None
    model: str | None = None


@app.get("/api/config")
async def get_config():
    key = get_api_key()
    return {
        "has_key": bool(key),
        "key_hint": f"…{key[-4:]}" if len(key) > 8 else "",
        "model": get_model(),
        "voices": VOICES,
        "default_voice": DEFAULT_VOICE,
        "data_dir": str(DATA_DIR),
    }


@app.post("/api/config")
async def set_config(cfg: ConfigIn):
    save_user_env(cfg.api_key, cfg.model)
    return await get_config()


@app.post("/api/config/test")
async def test_config():
    return await ai_coach.test_connection()


# ------------------------------------------------------------------ sessions
class SessionIn(BaseModel):
    voice: str | None = None


@app.get("/api/sessions")
async def list_sessions():
    return storage.list_sessions()


@app.post("/api/sessions")
async def new_session(body: SessionIn | None = None):
    voice = body.voice if body and body.voice in VOICES else DEFAULT_VOICE
    return storage.create_session(voice)


@app.get("/api/sessions/{sid}")
async def get_session(sid: str):
    return _session_or_404(sid)


@app.patch("/api/sessions/{sid}")
async def patch_session(sid: str, body: SessionIn):
    _session_or_404(sid)
    if body.voice in VOICES:
        storage.update_session(sid, voice=body.voice)
    return _session_or_404(sid)


@app.delete("/api/sessions/{sid}")
async def delete_session(sid: str):
    _session_or_404(sid)
    for name in storage.delete_session(sid):
        p = AUDIO_DIR / name
        if p.exists():
            p.unlink()
    return {"ok": True}


def _open_session(sid: str) -> dict[str, Any]:
    session = _session_or_404(sid)
    if session["phase"] >= 4:
        raise HTTPException(400, "This session is finished. Start a new session to keep debating.")
    return session


async def _save_upload(sid: str, file: UploadFile) -> tuple[str, str]:
    ext = Path(file.filename or "").suffix.lower()
    if ext not in MIME_BY_EXT:
        ext = ".webm" if "webm" in (file.content_type or "") else ext
    if ext not in MIME_BY_EXT:
        raise HTTPException(400, f"Unsupported audio type '{ext or file.content_type}'. Use mp3, wav, m4a, ogg or webm.")
    data = await file.read()
    if not data:
        raise HTTPException(400, "The audio file is empty.")
    if len(data) > MAX_UPLOAD:
        raise HTTPException(400, "Audio file is larger than 100 MB.")
    name = f"{sid}_{uuid.uuid4().hex[:8]}{ext}"
    (AUDIO_DIR / name).write_bytes(data)
    return name, MIME_BY_EXT[ext]


def _parse_timing(timing: str) -> dict[str, Any]:
    try:
        data = json.loads(timing or "{}")
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _user_phase(session: dict[str, Any]) -> int:
    return 1 if session["phase"] == 1 and not session["turns"] else 3


async def _store_turn(
    session: dict[str, Any], *, audio_file: str, mime: str, user_phase: int,
    result: ai_coach.TurnResult, metrics: dict[str, Any],
) -> dict[str, Any]:
    sid = session["id"]
    ai_phase = 2 if user_phase == 1 else 3
    metrics["assessment"] = result.assessment.model_dump()
    reply_audio, tts_warning = None, None
    try:
        mp3 = await tts_service.synthesize(result.debate_reply_text, session["voice"])
        reply_audio = mp3.name
    except Exception as e:  # TTS is a nice-to-have; keep the turn
        tts_warning = f"Voice generation failed ({e}). The text reply is still shown."
    turn = storage.add_turn(
        sid,
        user_phase=user_phase,
        ai_phase=ai_phase,
        audio_file=audio_file,
        mime=mime,
        transcript=result.verbatim_transcript,
        reply_text=result.debate_reply_text,
        reply_audio=reply_audio,
        feedback={
            **result.turn_feedback.model_dump(),
            "content_analysis": result.content_analysis.model_dump(),
        },
        metrics=metrics,
    )
    updates: dict[str, Any] = {"phase": ai_phase}
    if user_phase == 1 and result.detected_topic:
        updates["title"] = result.detected_topic[:80]
    storage.update_session(sid, **updates)
    return {
        "turn": turn,
        "session": storage.get_session(sid),
        "user_requested_end": result.user_requested_end,
        "tts_warning": tts_warning,
    }


# ---- manual mode: the app writes the prompt, the user runs it in Gemini and pastes the reply back
class PasteIn(BaseModel):
    text: str


@app.post("/api/sessions/{sid}/manual/prepare")
async def manual_prepare(sid: str, file: UploadFile | None = File(None), timing: str = Form("{}")):
    session = _open_session(sid)
    old = session.get("pending") or {}
    if old.get("audio_file"):
        (AUDIO_DIR / old["audio_file"]).unlink(missing_ok=True)
    audio_file, mime = ("", "")
    if file is not None and file.filename:
        audio_file, mime = await _save_upload(sid, file)
    timing_data = _parse_timing(timing)
    user_phase = _user_phase(session)
    storage.set_pending(sid, {
        "audio_file": audio_file,
        "mime": mime,
        "timing": timing_data,
        "user_phase": user_phase,
        "prompt": ai_coach.build_turn_prompt(user_phase, session["turns"], timing_data),
    })
    return storage.get_session(sid)


@app.post("/api/sessions/{sid}/manual/complete")
async def manual_complete(sid: str, body: PasteIn):
    session = _open_session(sid)
    pending = session.get("pending")
    if not pending:
        raise HTTPException(400, "There is no prompt waiting for a reply. Record or choose your audio first.")
    try:
        result = ai_coach.parse_manual_reply(body.text)
    except ai_coach.CoachError as e:
        raise HTTPException(400, str(e))
    metrics = ai_coach.finalize_result(result, pending.get("timing") or {})
    out = await _store_turn(
        session, audio_file=pending.get("audio_file") or "", mime=pending.get("mime") or "",
        user_phase=pending["user_phase"], result=result, metrics=metrics,
    )
    storage.set_pending(sid, None)
    out["session"] = storage.get_session(sid)
    return out


@app.delete("/api/sessions/{sid}/manual")
async def manual_cancel(sid: str):
    session = _session_or_404(sid)
    pending = session.get("pending") or {}
    if pending.get("audio_file"):
        (AUDIO_DIR / pending["audio_file"]).unlink(missing_ok=True)
    storage.set_pending(sid, None)
    return storage.get_session(sid)


@app.get("/api/sessions/{sid}/manual/final-prompt")
async def manual_final_prompt(sid: str):
    session = _session_or_404(sid)
    try:
        return {"prompt": ai_coach.build_final_prompt(session["turns"])}
    except ai_coach.CoachError as e:
        raise HTTPException(400, str(e))


@app.post("/api/sessions/{sid}/manual/final")
async def manual_final(sid: str, body: PasteIn):
    session = _session_or_404(sid)
    md = ai_coach.clean_report_markdown(body.text)
    if len(md) < 80:
        raise HTTPException(400, "That doesn't look like the full report. Copy Gemini's whole reply and paste it here.")
    return _save_final(session, md)


def _save_final(session: dict[str, Any], md: str) -> dict[str, Any]:
    """Store the report and the session's scores (for the progress view)."""
    md, report_scores = ai_coach.extract_report_scores(md)
    scores = ai_coach.session_scores(session["turns"], report_scores)
    storage.update_session(session["id"], final_report=md, phase=4, scores_json=json.dumps(scores))
    return storage.get_session(session["id"])


# ---- automatic mode (Gemini API key)
@app.post("/api/sessions/{sid}/turns")
async def add_turn(sid: str, file: UploadFile = File(...), timing: str = Form("{}")):
    session = _open_session(sid)
    name, mime = await _save_upload(sid, file)
    path = AUDIO_DIR / name
    timing_data = _parse_timing(timing)
    user_phase = _user_phase(session)
    try:
        result, metrics = await ai_coach.analyze_turn(
            audio_path=path, mime=mime, user_phase=user_phase,
            history=session["turns"], timing=timing_data,
        )
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return await _store_turn(session, audio_file=name, mime=mime, user_phase=user_phase, result=result, metrics=metrics)


@app.post("/api/sessions/{sid}/final")
async def final_report(sid: str, regenerate: bool = False):
    session = _session_or_404(sid)
    if session.get("final_report") and not regenerate:
        return session
    audio = [(AUDIO_DIR / t["audio_file"], t["mime"]) for t in session["turns"] if t["audio_file"]]
    md = await ai_coach.final_report(session["turns"], audio)
    return _save_final(session, md)


@app.get("/api/progress")
async def progress():
    """Scores of every finished session, oldest first (older sessions are scored on first view)."""
    out = []
    for sid in storage.finished_session_ids():
        s = storage.get_session(sid)
        if not s:
            continue
        scores = s.get("scores")
        if not scores and s["turns"]:
            _, report_scores = ai_coach.extract_report_scores(s["final_report"])
            scores = ai_coach.session_scores(s["turns"], report_scores)
            storage.update_session(sid, scores_json=json.dumps(scores))
        if scores:
            out.append({"id": sid, "date": s["created_at"], "title": s["title"], **scores})
    return out


@app.get("/api/sessions/{sid}/report.md")
async def export_report(sid: str):
    s = _session_or_404(sid)
    if not s.get("final_report"):
        raise HTTPException(400, "Generate the final report first.")
    lines = [s["final_report"], "", "---", "", "## Appendix: Full Session Transcript", ""]
    for t in s["turns"]:
        lines += [f"**Me (turn {t['idx'] + 1}, phase {t['user_phase']}):** {t['transcript']}", "",
                  f"**Debate partner (phase {t['ai_phase']}):** {t['reply_text']}", ""]
    stamp = datetime.now().strftime("%Y-%m-%d")
    return Response(
        "\n".join(lines),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="debate-report-{stamp}-{sid}.md"'},
    )


# ------------------------------------------------------------------ TTS
@app.get("/api/tts")
async def tts(text: str = Query(..., max_length=5000), voice: str = DEFAULT_VOICE, rate: str = "+0%"):
    try:
        path = await tts_service.synthesize(text, voice, rate)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Text-to-speech failed (needs internet): {e}")
    return FileResponse(path, media_type="audio/mpeg")


@app.get("/api/health")
async def health():
    return {"ok": True}


# ------------------------------------------------------------------ static
app.mount("/media/audio", StaticFiles(directory=AUDIO_DIR), name="audio")
app.mount("/media/tts", StaticFiles(directory=TTS_DIR), name="tts")
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
