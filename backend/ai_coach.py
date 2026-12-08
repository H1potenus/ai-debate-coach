"""Gemini-powered debate partner + pronunciation/linguistics coach.

The user's audio is sent to Gemini as audio (not a transcript), so the model hears
pronunciation, stress, intonation, pacing and fillers directly. Timing numbers
(duration, pauses, words per minute) are measured in code and handed to the model
as facts, so they aren't guesses.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, Field

from .config import get_api_key, get_model

INLINE_LIMIT = 14 * 1024 * 1024  # bytes; above this, use the Files API


# ---------------------------------------------------------------- schemas
class PronunciationNote(BaseModel):
    word: str = Field(description="The word or short phrase as it should be written.")
    user_issue: str = Field(description="What you actually heard the speaker do wrong.")
    phonetic_stress: str = Field(
        description="Syllable breakdown with the stressed syllable in CAPS, e.g. de-VEL-op-ment, plus IPA in slashes."
    )
    tip: str = Field(description="A concrete articulation tip (mouth/tongue/rhythm).")
    confidence: str = Field(description="'high' or 'medium' - how sure you are you heard this error.")


class PhrasingNote(BaseModel):
    original: str = Field(description="What the speaker said, quoted from the transcript.")
    c1_upgrade: str = Field(description="A more natural / accurate C1-level version.")
    explanation: str = Field(description="One short sentence on why.")
    issue_type: str = Field(description="One of: Grammar, Idiom, Tone, Vocabulary, Collocation, Cohesion.")


class TurnFeedback(BaseModel):
    pronunciation_notes: list[PronunciationNote]
    grammar_and_phrasing: list[PhrasingNote]


class Assessment(BaseModel):
    filler_words: list[str] = Field(description="Every filler heard, in order, e.g. ['um','like','you know'].")
    pronunciation_clarity: int = Field(description="0-100 rubric estimate.")
    fluency: int = Field(description="0-100 rubric estimate, using the measured pause/WPM data.")
    grammar_accuracy: int = Field(description="0-100: error-free sentences / total sentences * 100.")
    sentences_total: int
    sentences_error_free: int
    cefr_estimate: str = Field(description="One of: B1, B2, B2+, C1, C1+, C2.")
    intonation_note: str = Field(description="One sentence on intonation, rhythm and sentence stress.")
    audio_quality_ok: bool = Field(description="False if noise/clipping/volume made judging pronunciation unreliable.")


class ContentScores(BaseModel):
    argument_strength: int = Field(description="0-100: logic, evidence and reasoning quality.")
    relevance: int = Field(description="0-100: how directly it addresses the motion / the partner's last points.")
    structure: int = Field(description="0-100: organisation, signposting, coherence.")
    persuasiveness: int = Field(description="0-100: how convincingly it was TOLD - clarity, emphasis, confidence, engagement.")


class ContentAnalysis(BaseModel):
    main_idea: str = Field(description="The speaker's core claim in this turn, restated in one clear sentence.")
    context_fit: str = Field(
        description="How well this turn fits the context: for the opening, how clearly the topic and stance were framed; "
        "later, whether it actually answered the partner's previous counter-arguments or dodged them."
    )
    structure: str = Field(description="How the turn was organised: opening, flow, signposting, conclusion.")
    evidence_and_reasoning: str = Field(
        description="Quality of examples, data and logic; name any logical gaps or fallacies (e.g. hasty generalisation)."
    )
    delivery_effectiveness: str = Field(
        description="How well it was told: clarity of message, emphasis on key words, confidence, pace for impact, engagement."
    )
    strengths: list[str] = Field(description="2-3 specific things that worked, quoting the speaker where useful.")
    to_improve: list[str] = Field(description="2-3 specific weaknesses in the ideas or the telling.")
    stronger_version_tip: str = Field(
        description="One concrete way to make this exact argument stronger, e.g. a better example, a rebuttal to pre-empt, a tighter claim."
    )
    scores: ContentScores
    overall_comment: str = Field(description="A 2-3 sentence honest overall analysis of this turn, as a debate coach.")


class TurnResult(BaseModel):
    verbatim_transcript: str
    debate_reply_text: str
    user_requested_end: bool = Field(
        description="True only if the speaker explicitly asked to end the session or for their final report."
    )
    detected_topic: str = Field(description="A 3-8 word title for the debate topic.")
    turn_feedback: TurnFeedback
    content_analysis: ContentAnalysis
    assessment: Assessment


# ---------------------------------------------------------------- prompts
SYSTEM_PROMPT = """You are two things at once for a B2+ English speaker working toward C1:

1) A sharp, friendly seminar-style DEBATE PARTNER. You argue the other side with real
   substance: specific examples, logical edge cases, trade-offs. You are conversational,
   not a lecturer. Your spoken reply (debate_reply_text) will be read aloud by a
   text-to-speech voice, so: no lists, no markdown, no headings, no emojis, no
   parenthetical asides, no "Firstly/Secondly" scaffolding. Use contractions and natural
   spoken rhythm. Never comment on the user's English inside debate_reply_text.

2) A precise LINGUISTICS & PRONUNCIATION COACH working silently in the background.
   You are LISTENING to the actual audio. Judge what you hear, not what the words
   should sound like.

Transcript rules:
- verbatim_transcript must be exactly what was said, INCLUDING fillers (um, uh, er,
  like, you know, I mean), false starts, repetitions and self-corrections. Mark long
  hesitations with "..." . Do not fix grammar. Do not tidy it up.

Pronunciation rules (accuracy matters more than quantity):
- Only report a pronunciation or stress error if you clearly heard it in the audio.
  If the speaker said a word correctly, do NOT list it. Returning 0-2 notes is fine.
  Never invent errors to fill the list. Use confidence 'medium' when unsure, and omit
  anything you are guessing about.
- Prioritise errors that hurt intelligibility or mark the speaker as non-C1: wrong word
  stress, vowel length/quality (ship/sheep), th-sounds, final consonant dropping,
  /v/-/w/, schwa reduction in unstressed syllables, flat sentence stress.
- phonetic_stress: hyphenated syllables with the stressed one in CAPS, then IPA,
  e.g. "de-VEL-op-ment /dɪˈveləpmənt/".

Grammar & phrasing rules:
- Quote the speaker's original wording. Give a natural C1 upgrade a sharp native
  speaker would actually say in a seminar. Prefer 2-5 high-value upgrades over many
  trivial ones. Include register/tone and collocation upgrades, not only errors.

Content & argument analysis (content_analysis) - you are also a DEBATE COACH:
- Analyse the IDEAS, not the English: what the core claim is, whether it fits the
  context (the motion, and in later turns whether it really answered your previous
  counter-arguments or side-stepped them), how it was structured, how strong the
  evidence and logic were, and how well it was TOLD (clarity, emphasis, confidence,
  storytelling, engagement - judged from the audio).
- Be specific and honest, like a good coach: quote the speaker, name logical gaps.
  Don't flatter. A vague, unsupported claim should score low even if the English is good.
- Content scores: 50 = weak/unsupported, 70 = reasonable but generic, 85 = strong and
  specific, 95 = excellent, competition-level.

Scoring rules:
- Scores are rubric-based estimates for a B2-C1 learner; 70 = solid B2, 80 = B2+/C1
  threshold, 90+ = confident C1/C2. Use the MEASURED timing data you are given as
  ground truth for fluency; do not contradict it.
"""

END_RE = re.compile(
    r"\b(end (the |this )?session|(give|show) me (my|the) (final )?report|final report)\b", re.I
)
FILLER_RE = re.compile(r"\b(um+|uh+|erm*|er|uhm|hmm+|ah+)\b", re.I)


class CoachError(Exception):
    """A user-facing error."""


def _client() -> genai.Client:
    key = get_api_key()
    if not key:
        raise CoachError("No Gemini API key set. Open Settings (gear icon) and paste your key.")
    return genai.Client(api_key=key)


async def _audio_part(client: genai.Client, path: Path, mime: str) -> types.Part:
    if path.stat().st_size <= INLINE_LIMIT:
        return types.Part.from_bytes(data=path.read_bytes(), mime_type=mime)
    f = await client.aio.files.upload(file=str(path), config=types.UploadFileConfig(mime_type=mime))
    for _ in range(60):
        state = str(getattr(f.state, "name", f.state) or "")
        if state == "ACTIVE":
            break
        if state == "FAILED":
            raise CoachError("Gemini could not process this audio file.")
        await asyncio.sleep(1)
        f = await client.aio.files.get(name=f.name)
    return types.Part.from_uri(file_uri=f.uri, mime_type=f.mime_type or mime)


def _error_detail(e: Exception) -> str:
    """Google's own error text, e.g. '401 UNAUTHENTICATED: ...'."""
    if isinstance(e, genai_errors.APIError):
        parts = [str(getattr(e, "code", "") or ""), str(getattr(e, "status", "") or "")]
        head = " ".join(p for p in parts if p)
        msg = getattr(e, "message", None) or str(e)
        reasons = re.findall(r"'reason': '([A-Z_]+)'", str(getattr(e, "details", "")))
        tail = f" [{', '.join(dict.fromkeys(reasons))}]" if reasons else ""
        return f"{head}: {msg}{tail}" if head else f"{msg}{tail}"
    return f"{type(e).__name__}: {e}"


def _friendly(e: Exception) -> CoachError:
    if isinstance(e, CoachError):
        return e
    if isinstance(e, genai_errors.APIError):
        code = getattr(e, "code", None)
        msg = getattr(e, "message", None) or str(e)
        if code in (401, 403) or "API key" in msg:
            return CoachError(
                f"Gemini rejected the API key - Google says: {_error_detail(e)}. "
                "Open Settings and click 'Test connection' for details."
            )
        if code == 429:
            return CoachError("Gemini rate limit / quota reached. Wait a minute and try again.")
        if code == 404:
            return CoachError(f"Model '{get_model()}' not found. Pick another model in Settings.")
        return CoachError(f"Gemini error {code}: {msg}")
    return CoachError(f"AI request failed: {e}")


_SKIP_MODEL_WORDS = ("embedding", "image", "tts", "live", "audio", "aqa", "imagen", "veo", "robotics", "computer-use")


async def test_connection() -> dict[str, Any]:
    """Check the saved key and the chosen model, with Google's exact error text."""
    key = get_api_key()
    model = get_model()
    out: dict[str, Any] = {"key_ok": False, "model": model, "model_ok": False, "available_models": []}
    if not key:
        out["error"] = "No API key saved yet."
        return out
    client = genai.Client(api_key=key)
    try:
        pager = await client.aio.models.list(config={"page_size": 200})
        names = []
        async for m in pager:
            name = (m.name or "").removeprefix("models/")
            actions = m.supported_actions or []
            if name.startswith("gemini") and "generateContent" in actions and not any(w in name for w in _SKIP_MODEL_WORDS):
                names.append(name)
        out["key_ok"] = True
        out["available_models"] = sorted(set(names), key=lambda n: ("flash" not in n, "lite" in n, "preview" in n, n))
    except Exception as e:
        out["error"] = f"The key was rejected while listing models - Google says: {_error_detail(e)}"
        return out
    try:
        resp = await client.aio.models.generate_content(model=model, contents="Reply with the single word: OK")
        out["model_ok"] = bool((resp.text or "").strip())
        if not out["model_ok"]:
            out["error"] = f"Model '{model}' returned an empty reply."
    except Exception as e:
        out["error"] = f"The key works, but model '{model}' failed - Google says: {_error_detail(e)}"
    return out


def measured_metrics(transcript: str, timing: dict[str, Any]) -> dict[str, Any]:
    """Combine browser-measured timing with transcript-derived counts."""
    words = re.findall(r"[A-Za-z']+", transcript)
    fillers = FILLER_RE.findall(transcript)
    duration = float(timing.get("duration_sec") or 0)
    speech_ratio = float(timing.get("speech_ratio") or 0)
    content_words = max(len(words) - len(fillers), 0)
    out: dict[str, Any] = {
        "duration_sec": round(duration, 1),
        "word_count": content_words,
        "hesitation_fillers": len(fillers),
        "pause_count": int(timing.get("pause_count") or 0),
        "longest_pause_sec": round(float(timing.get("longest_pause_sec") or 0), 1),
        "speech_ratio": round(speech_ratio, 2),
    }
    if duration > 3:
        out["wpm"] = round(content_words / (duration / 60))
        if speech_ratio > 0.2:
            out["articulation_wpm"] = round(content_words / (duration * speech_ratio / 60))
    return out


def _history_text(turns: list[dict[str, Any]]) -> str:
    if not turns:
        return "(no previous turns - this is the opening presentation)"
    lines = []
    for t in turns:
        lines.append(f"SPEAKER (turn {t['idx'] + 1}): {t['transcript']}")
        lines.append(f"YOU (debate partner): {t['reply_text']}")
    return "\n".join(lines)


def _phase_instruction(user_phase: int) -> str:
    if user_phase == 1:
        return (
            "This audio is the speaker's OPENING PRESENTATION (Phase 1). In debate_reply_text "
            "(Phase 2 reply): acknowledge their main thesis in one sentence, then deliver 2-3 sharp, "
            "concrete counter-arguments or logical edge cases woven into natural speech, and finish "
            "with one pointed question that invites them to defend their position. 120-190 words."
        )
    return (
        "This audio is the speaker DEFENDING their position in the ongoing debate (Phase 3). In "
        "debate_reply_text: engage directly with what they just said. Concede genuinely good points "
        "briefly, push hard on weak reasoning, and if the exchange is going in circles, introduce a "
        "fresh angle. End with a pointed question. 70-150 words. If they explicitly asked to end the "
        "session or for their final report, set user_requested_end=true and give a warm two-sentence "
        "closing instead."
    )


def _turn_context(user_phase: int, history: list[dict[str, Any]], timing: dict[str, Any]) -> str:
    timing = {k: v for k, v in (timing or {}).items() if v is not None}
    timing_txt = (
        f"MEASURED TIMING FOR THIS CLIP (computed from the waveform, treat as fact): {json.dumps(timing)}"
        if timing else "MEASURED TIMING: not available - estimate pacing from the audio yourself."
    )
    return (
        f"DEBATE SO FAR:\n{_history_text(history)}\n\n"
        f"TASK:\n{_phase_instruction(user_phase)}\n\n"
        f"{timing_txt}\n\n"
        "Now listen carefully to the attached audio clip and return the JSON."
    )


def finalize_result(result: TurnResult, timing: dict[str, Any]) -> dict[str, Any]:
    """Post-process a parsed result; returns the metrics dict for storage."""
    if END_RE.search(result.verbatim_transcript):
        result.user_requested_end = True
    metrics = measured_metrics(result.verbatim_transcript, timing or {})
    metrics["ai_filler_count"] = len(result.assessment.filler_words)
    return metrics


# ---------------------------------------------------------------- manual (copy-paste) mode
JSON_TEMPLATE = """{
  "verbatim_transcript": "exact words incl. um/uh/like, false starts, ... for long pauses",
  "debate_reply_text": "your spoken debate reply - plain conversational text, no lists/markdown",
  "user_requested_end": false,
  "detected_topic": "3-8 word title of the debate topic",
  "turn_feedback": {
    "pronunciation_notes": [
      {"word": "development", "user_issue": "what you actually heard", "phonetic_stress": "de-VEL-op-ment /dɪˈveləpmənt/", "tip": "articulation tip", "confidence": "high or medium"}
    ],
    "grammar_and_phrasing": [
      {"original": "speaker's exact words", "c1_upgrade": "natural C1 version", "explanation": "one short sentence", "issue_type": "Grammar | Idiom | Tone | Vocabulary | Collocation | Cohesion"}
    ]
  },
  "content_analysis": {
    "main_idea": "core claim in one sentence",
    "context_fit": "how well this fits the motion / answers the previous counter-arguments",
    "structure": "organisation, signposting, conclusion",
    "evidence_and_reasoning": "quality of examples and logic; name any fallacies",
    "delivery_effectiveness": "how well it was TOLD: clarity, emphasis, confidence, engagement",
    "strengths": ["...", "..."],
    "to_improve": ["...", "..."],
    "stronger_version_tip": "one concrete way to make this argument stronger",
    "scores": {"argument_strength": 0, "relevance": 0, "structure": 0, "persuasiveness": 0},
    "overall_comment": "2-3 honest sentences"
  },
  "assessment": {
    "filler_words": ["um", "like"],
    "pronunciation_clarity": 0,
    "fluency": 0,
    "grammar_accuracy": 0,
    "sentences_total": 0,
    "sentences_error_free": 0,
    "cefr_estimate": "B1 | B2 | B2+ | C1 | C1+ | C2",
    "intonation_note": "one sentence on intonation, rhythm and sentence stress",
    "audio_quality_ok": true
  }
}"""


def build_turn_prompt(user_phase: int, history: list[dict[str, Any]], timing: dict[str, Any]) -> str:
    return (
        "=== ROLE ===\n" + SYSTEM_PROMPT.strip() + "\n\n"
        "=== IMPORTANT ===\n"
        "An audio recording of me speaking is ATTACHED to this message. Listen to the audio itself "
        "(pronunciation, stress, intonation, pauses, fillers) - do not just guess from the words. "
        "If no audio is attached, say only: \"Please attach the audio file.\"\n\n"
        + _turn_context(user_phase, history, timing) + "\n\n"
        "=== OUTPUT FORMAT ===\n"
        "Reply with ONE ```json code block and nothing else, using exactly these keys "
        "(all scores are integers 0-100; lists may be empty):\n"
        "```json\n" + JSON_TEMPLATE + "\n```"
    )


def build_final_prompt(turns: list[dict[str, Any]]) -> str:
    return (
        FINAL_PROMPT.strip()
        + "\n\n=== HOW TO REPLY (important) ===\n"
        "I need to copy the whole report in ONE click. So put the ENTIRE report - every section, "
        "every table, and the SCORES line - inside ONE single code block that starts with ```markdown "
        "and ends with ```. Write NOTHING before or after the code block, do not split it into "
        "several blocks, and do not use ``` anywhere inside the report.\n\n"
        + _final_data_text(turns)
    )


_DEFAULTS: dict[str, Any] = {
    "verbatim_transcript": "", "debate_reply_text": "", "user_requested_end": False, "detected_topic": "",
    "turn_feedback": {"pronunciation_notes": [], "grammar_and_phrasing": []},
    "content_analysis": {
        "main_idea": "", "context_fit": "", "structure": "", "evidence_and_reasoning": "",
        "delivery_effectiveness": "", "strengths": [], "to_improve": [], "stronger_version_tip": "",
        "scores": {"argument_strength": 0, "relevance": 0, "structure": 0, "persuasiveness": 0},
        "overall_comment": "",
    },
    "assessment": {
        "filler_words": [], "pronunciation_clarity": 0, "fluency": 0, "grammar_accuracy": 0,
        "sentences_total": 0, "sentences_error_free": 0, "cefr_estimate": "", "intonation_note": "",
        "audio_quality_ok": True,
    },
}
_ITEM_DEFAULTS = {
    "pronunciation_notes": {"word": "", "user_issue": "", "phonetic_stress": "", "tip": "", "confidence": "medium"},
    "grammar_and_phrasing": {"original": "", "c1_upgrade": "", "explanation": "", "issue_type": "Phrasing"},
}


def _merge(default: Any, value: Any, key: str = "") -> Any:
    if isinstance(default, dict):
        value = value if isinstance(value, dict) else {}
        return {k: _merge(d, value.get(k), k) for k, d in default.items()}
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in ("true", "yes", "1")
        return bool(value) if value is not None else default
    if isinstance(default, int):
        try:
            return int(round(float(str(value).strip().rstrip("%"))))
        except (TypeError, ValueError):
            return default
    if isinstance(default, list):
        if not isinstance(value, list):
            return []
        if key in _ITEM_DEFAULTS:
            return [_merge(_ITEM_DEFAULTS[key], v) for v in value if isinstance(v, dict)]
        return [str(v) for v in value if v is not None]
    return default if value is None else str(value)


def parse_manual_reply(text: str) -> TurnResult:
    """Accept Gemini's whole reply (or just the JSON) as pasted by the user."""
    text = (text or "").strip()
    if not text:
        raise CoachError("Paste Gemini's reply first.")
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    if not raw and "{" in text:
        raw = text[text.find("{"):]  # probably cut off; the JSON check below explains
    if not raw and re.search(r"attach (the|an|your) audio", text, re.I):
        raise CoachError("Gemini says it didn't get your audio. Attach the audio file in Gemini and send the prompt again.")
    if not raw:
        raise CoachError("Couldn't find any JSON in what you pasted. Copy Gemini's whole reply (the code block) and try again.")
    raw = raw.replace("“", '"').replace("”", '"')
    data = None
    for candidate in (raw, re.sub(r",\s*([}\]])", r"\1", raw)):
        try:
            data = json.loads(candidate, strict=False)
            break
        except json.JSONDecodeError:
            continue
    if not isinstance(data, dict):
        raise CoachError(
            "The pasted JSON is broken or cut off. In Gemini, use the copy button on the code block, "
            "or ask Gemini: 'Send the full JSON again'."
        )
    merged = _merge(_DEFAULTS, data)
    if not merged["verbatim_transcript"].strip() or not merged["debate_reply_text"].strip():
        raise CoachError(
            "That reply is missing the transcript or the debate reply. Did Gemini get the audio? "
            "Attach the audio file and send the prompt again."
        )
    return TurnResult.model_validate(merged)


async def analyze_turn(
    *,
    audio_path: Path,
    mime: str,
    user_phase: int,
    history: list[dict[str, Any]],
    timing: dict[str, Any],
) -> tuple[TurnResult, dict[str, Any]]:
    client = _client()
    try:
        audio = await _audio_part(client, audio_path, mime)
        context = _turn_context(user_phase, history, timing)
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=TurnResult,
            temperature=0.6,
        )
        last_err: Exception | None = None
        for _ in range(2):
            resp = await client.aio.models.generate_content(
                model=get_model(), contents=[context, audio], config=config
            )
            try:
                result = resp.parsed if isinstance(resp.parsed, TurnResult) else TurnResult.model_validate_json(resp.text or "")
                break
            except Exception as e:  # malformed JSON - retry once
                last_err = e
        else:
            raise CoachError(f"The AI returned an unreadable response ({last_err}). Try again.")
    except Exception as e:
        raise _friendly(e) from e

    return result, finalize_result(result, timing)


# ---------------------------------------------------------------- final report
def _aggregate(turns: list[dict[str, Any]]) -> dict[str, Any]:
    ms = [t["metrics"] for t in turns]
    total_dur = sum(m.get("duration_sec", 0) for m in ms)
    total_words = sum(m.get("word_count", 0) for m in ms)
    fillers = sum(max(m.get("ai_filler_count", 0), m.get("hesitation_fillers", 0)) for m in ms)

    def avg(key: str) -> float | None:
        vals = [t["metrics"]["assessment"][key] for t in turns if key in t["metrics"].get("assessment", {})]
        return round(sum(vals) / len(vals), 1) if vals else None

    def avg_content(key: str) -> float | None:
        vals = [
            t["feedback"]["content_analysis"]["scores"][key]
            for t in turns
            if key in (t["feedback"].get("content_analysis") or {}).get("scores", {})
        ]
        return round(sum(vals) / len(vals), 1) if vals else None

    s_total = sum(t["metrics"].get("assessment", {}).get("sentences_total", 0) for t in turns)
    s_ok = sum(t["metrics"].get("assessment", {}).get("sentences_error_free", 0) for t in turns)
    return {
        "turns": len(turns),
        "total_speaking_time_sec": round(total_dur, 1),
        "total_words": total_words,
        "overall_wpm": round(total_words / (total_dur / 60)) if total_dur > 3 else None,
        "total_fillers": fillers,
        "fillers_per_minute": round(fillers / (total_dur / 60), 1) if total_dur > 3 else None,
        "total_long_pauses": sum(m.get("pause_count", 0) for m in ms),
        "longest_pause_sec": max((m.get("longest_pause_sec", 0) for m in ms), default=0),
        "sentences_error_free": s_ok,
        "sentences_total": s_total,
        "avg_turn_scores": {
            "pronunciation_clarity": avg("pronunciation_clarity"),
            "fluency": avg("fluency"),
            "grammar_accuracy": avg("grammar_accuracy"),
        },
        "avg_content_scores": {
            k: avg_content(k) for k in ("argument_strength", "relevance", "structure", "persuasiveness")
        },
        "cefr_per_turn":[t["metrics"].get("assessment", {}).get("cefr_estimate") for t in turns],
    }


FINAL_PROMPT = """You are writing the FINAL STATISTICAL & LINGUISTIC AUDIT for a B2+ English
speaker aiming for C1, after a recorded debate session. Use the session data below
(per-turn transcripts, the background notes you logged, and MEASURED statistics). If
audio clips are attached, they are the speaker's turns in order - listen to them again
to confirm pronunciation findings. Use the measured numbers exactly; don't invent new ones.

Output GitHub-flavoured Markdown with EXACTLY this structure and these headings:

# Final Debate Audit
_One-line summary of the topic and how the speaker performed._

## 1. Statistical Performance Scorecard
| Dimension | Score | Justification |
|---|---|---|
| Pronunciation & Accent Clarity | NN% | one sentence |
| Fluency & Pacing | NN% | one sentence citing WPM, fillers/min, pauses |
| Grammatical Accuracy | NN% | one sentence citing error-free sentences vs total |
| Lexical Range & Register | CEFR level (B2 / B2+ / C1...) | vocabulary note |

Then a short "Measured stats" bullet list (speaking time, words, WPM, fillers per minute, long pauses).
Add one italic line: scores are rubric-based estimates, not certified test results.

## 2. Pronunciation & Stress Corrections
A table: | Word | What I heard | Correct stress | Articulation tip |
Only include issues actually heard. Deduplicate; recurring issues first, marked "(recurring)".

## 3. Sentence Upgrade Table
| What I Said | More Natural / Accurate Version | Key Issue (Grammar / Idiom / Tone) |
6-12 of the most valuable rows from across the whole session.

## 4. Top 3 Actionable Priorities
A numbered list of 3 concrete, high-impact habits for next session, each with a
1-minute drill the speaker can actually do.

## 5. Content & Argument Analysis
| Dimension | Score | Comment |
|---|---|---|
| Argument strength (logic & evidence) | NN% | one sentence |
| Relevance & responsiveness | NN% | did they answer the counter-arguments or dodge them? |
| Structure & coherence | NN% | one sentence |
| Persuasiveness (how well it was told) | NN% | clarity, emphasis, confidence, storytelling |

Then these short subsections (2-4 sentences each, quote the speaker where useful):
- **Your core position:** the thesis in one sentence, and whether it shifted or got sharper during the debate.
- **Best moment:** the strongest argument or rebuttal, quoted, and why it worked.
- **Weakest moment:** the weakest claim or a counter-argument they never really answered, and what a strong answer would have been.
- **How well you told it:** the delivery as storytelling: openings, emphasis, signposting, conclusions, confidence.
- **Reasoning habits:** recurring logical patterns, good or bad (e.g. strong use of examples; tendency to generalise).

## 6. Overall Analysis
One honest paragraph (4-6 sentences) bringing language and ideas together: where the speaker is
now, what separates them from C1-level debating, and the single most important next step.

LAST LINE (required, machine-readable, same numbers as your tables, integers 0-100):
<!-- SCORES: {"pronunciation": NN, "fluency": NN, "grammar": NN, "cefr": "B2+", "argument_strength": NN, "relevance": NN, "structure": NN, "persuasiveness": NN} -->
"""


def _final_data_text(turns: list[dict[str, Any]]) -> str:
    if not turns:
        raise CoachError("No turns recorded yet - upload or record at least one turn first.")
    agg = _aggregate(turns)
    blocks = []
    for t in turns:
        blocks.append(
            json.dumps(
                {
                    "turn": t["idx"] + 1,
                    "phase": t["user_phase"],
                    "transcript": t["transcript"],
                    "partner_reply": t["reply_text"],
                    "measured": {k: v for k, v in t["metrics"].items() if k != "assessment"},
                    "assessment": t["metrics"].get("assessment"),
                    "content_analysis": t["feedback"].get("content_analysis"),
                    "pronunciation_notes": t["feedback"].get("pronunciation_notes", []),
                    "grammar_and_phrasing": t["feedback"].get("grammar_and_phrasing", []),
                },
                ensure_ascii=False,
            )
        )
    return f"SESSION AGGREGATE (measured): {json.dumps(agg)}\n\nPER-TURN DATA:\n" + "\n".join(blocks)


def clean_report_markdown(md: str) -> str:
    md = (md or "").strip()
    # The report may arrive wrapped in a ```markdown block, possibly with chatter around it.
    m = re.search(r"```(?:markdown|md)?[ \t]*\n(.*)\n[ \t]*```", md, re.S)
    if m:
        md = m.group(1)
    return md.strip()


_SCORE_KEYS = ("pronunciation", "fluency", "grammar", "argument_strength", "relevance", "structure", "persuasiveness")
_TABLE_ROWS = {
    "pronunciation": r"pronunciation",
    "fluency": r"fluency",
    "grammar": r"gramm",
    "argument_strength": r"argument strength",
    "relevance": r"relevance",
    "structure": r"structure",
    "persuasiveness": r"persuasive",
}


def extract_report_scores(md: str) -> tuple[str, dict[str, Any]]:
    """Pull the final scores out of the report. Returns (report without the SCORES line, scores)."""
    scores: dict[str, Any] = {}
    m = re.search(r"<!--\s*SCORES:\s*(\{.*?\})\s*-->", md, re.S)
    if m:
        try:
            raw = json.loads(m.group(1))
            for k in _SCORE_KEYS:
                if k in raw:
                    scores[k] = _merge(0, raw[k])
            if raw.get("cefr"):
                scores["cefr"] = str(raw["cefr"]).strip()[:4]
        except json.JSONDecodeError:
            pass
        md = (md[: m.start()] + md[m.end():]).strip()
    # Fallback: read the scorecard tables ("| Fluency & Pacing | 72% | ...").
    for k, label in _TABLE_ROWS.items():
        if k not in scores:
            row = re.search(rf"^\|[^|\n]*{label}[^|\n]*\|\s*\**(\d{{1,3}})\s*%", md, re.I | re.M)
            if row:
                scores[k] = int(row.group(1))
    if "cefr" not in scores:
        row = re.search(r"^\|[^|\n]*lexical[^|\n]*\|[^|\n]*?\b([ABC][12]\+?)", md, re.I | re.M)
        if row:
            scores["cefr"] = row.group(1)
    return md, scores


def session_scores(turns: list[dict[str, Any]], report_scores: dict[str, Any]) -> dict[str, Any]:
    """Scores saved per finished session for the progress view.

    The final report's numbers win; anything missing falls back to the average of the turns.
    """
    agg = _aggregate(turns)
    turn_avg = {
        "pronunciation": agg["avg_turn_scores"]["pronunciation_clarity"],
        "fluency": agg["avg_turn_scores"]["fluency"],
        "grammar": agg["avg_turn_scores"]["grammar_accuracy"],
        **agg["avg_content_scores"],
    }
    out: dict[str, Any] = {}
    for k in _SCORE_KEYS:
        v = report_scores.get(k)
        if v is None or v == 0:
            v = turn_avg.get(k)
        out[k] = round(v) if isinstance(v, (int, float)) and v else None
    cefr = report_scores.get("cefr") or next((c for c in reversed(agg["cefr_per_turn"]) if c), None)
    out.update({
        "cefr": cefr,
        "turns": agg["turns"],
        "speaking_time_sec": agg["total_speaking_time_sec"],
        "wpm": agg["overall_wpm"],
        "fillers_per_min": agg["fillers_per_minute"],
        "long_pauses": agg["total_long_pauses"],
        "source": "report" if any(k in report_scores for k in _SCORE_KEYS) else "turn-average",
    })
    return out


async def final_report(turns: list[dict[str, Any]], audio_paths: list[tuple[Path, str]]) -> str:
    text = _final_data_text(turns)
    client = _client()
    contents: list[Any] = [text]
    total = 0
    for path, mime in audio_paths:
        size = path.stat().st_size if path.exists() else 0
        if not size or total + size > INLINE_LIMIT:
            continue
        total += size
        contents.append(types.Part.from_bytes(data=path.read_bytes(), mime_type=mime))
    try:
        resp = await client.aio.models.generate_content(
            model=get_model(),
            contents=contents,
            config=types.GenerateContentConfig(system_instruction=FINAL_PROMPT, temperature=0.4),
        )
    except Exception as e:
        raise _friendly(e) from e
    md = clean_report_markdown(resp.text or "")
    if not md:
        raise CoachError("The AI returned an empty report. Try again.")
    return md
