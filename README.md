<p align="center">
  <img src="assets/icon.png" width="96" alt="AI Debate Coach icon">
</p>

<h1 align="center">AI Debate Partner & Pronunciation Coach</h1>

<p align="center">
  Practise spoken English by debating an AI partner that argues back out loud,<br>
  and get feedback on your <b>actual audio</b>: pronunciation, word stress, pacing, pauses and filler words.
</p>

<p align="center">
  <a href="https://github.com/H1potenus/ai-debate-coach/releases/latest"><img src="https://img.shields.io/github/v/release/H1potenus/ai-debate-coach?label=download&style=for-the-badge" alt="Download"></a>
  <img src="https://img.shields.io/badge/platform-Windows-0078D6?style=for-the-badge" alt="Windows">
  <img src="https://img.shields.io/badge/license-MIT-green?style=for-the-badge" alt="MIT">
</p>

![Main screen](docs/screenshots/01-main.png)

Built for B2+ English speakers working toward C1. You present a topic out loud, an AI partner
argues back with a real voice, and in the background it listens to your recording for pronunciation,
word stress, pacing, pauses and filler words. At the end you get a final audit with scores, stress
corrections, a sentence-upgrade table and your top 3 priorities.

## ⬇ Download

1. Go to [**Releases**](https://github.com/H1potenus/ai-debate-coach/releases/latest) and download **`AIDebateCoach.exe`** (Windows 10/11, ~35 MB, no install, no Python needed).
2. Double-click it. A console window opens and your browser opens the app. Keep the console open while you practise; close it to quit.

> Windows SmartScreen may warn you because the .exe isn't code-signed. Click **More info → Run anyway**.

**No API key is required.** The default *Manual mode* works with your normal Google account through
[Google AI Studio](https://aistudio.google.com/) or the [Gemini app](https://gemini.google.com/app).
If you have a Gemini API key, switch to *Automatic* in ⚙️ Settings and the app talks to Gemini for you.

## Screenshots

| How to use | Settings (Automatic mode) |
|---|---|
| ![How to use](docs/screenshots/02-how-to-use.png) | ![Settings](docs/screenshots/03-settings.png) |

**Light mode**

![Light mode](docs/screenshots/04-light-mode.png)

## Quick start

1. Record with the **Record** button (allow the microphone), or drag in an mp3/wav/m4a/ogg/webm file.
   Listen back, then click **Create Gemini prompt**.
2. Click **📋 Copy prompt** and **⬇ Download my audio**. Open
   [Google AI Studio](https://aistudio.google.com/prompts/new_chat) (recommended: Gemini 2.5 Pro or Flash)
   or the [Gemini app](https://gemini.google.com/app), start a new chat, paste the prompt, attach the audio
   with **+**, and send.
3. Copy Gemini's reply (the copy button on its code block), paste it into the app, and click **Add to debate**.
   Your partner speaks the reply, and the Feedback panel fills in.

Each prompt contains the whole debate so far, so you can use a fresh Gemini chat for every turn.
The final report works the same way: **Finish & get report** gives you a prompt (no audio
needed). Paste Gemini's report back, then **Export report**.

Every launch starts with a fresh, empty debate. Past debates are under **History** and your scores
under **Progress**. Refreshing the page keeps the current debate.

Your sessions, recordings and cached voice clips are stored **only on your PC**, in `%LOCALAPPDATA%\AIDebateCoach`.
The app needs an internet connection for Gemini and the voices; the interface itself is fully local.

## How a session works

| Phase | You | The AI |
|---|---|---|
| 1 · Presentation | Present your position (1–3 min) | Listens without interrupting |
| 2 · Counter-arguments | | Sums up your thesis and gives 2–3 sharp counter-arguments, spoken aloud |
| 3 · Debate | Defend, again and again | Responds like a seminar peer and logs language notes for each turn |
| 4 · Final report | Click **Finish & get report**, or *say* "end session" | Writes the full report. Export it with **Export report** |

The **Feedback** panel on the right shows the selected turn:
- **Ideas**: your main idea in one sentence; whether you framed the topic well or actually
  answered the counter-arguments; structure, evidence and reasoning; how well you *told* it
  (clarity, emphasis, confidence); what worked and what to improve; one tip to make the argument
  stronger; and four scores (Argument, Relevance, Structure, Persuasion).
- **Pronounce**: words you got wrong, stress breakdown (e.g. `de-VEL-op-ment`) and a tip.
  🔊 plays the word at normal speed and 🐢 plays it slowly.
- **Phrasing**: what you said compared with a C1 upgrade, which you can also play.
- **Delivery**: *measured* stats (duration, words per minute, long pauses, speaking time) and the
  AI's *rubric estimates* (clarity, fluency, grammar, CEFR level).

The final report has six sections: scorecard, pronunciation and stress fixes, sentence-upgrade
table, top 3 priorities, **content & argument analysis** (best moment, weakest moment, how well you
told it, reasoning habits), and an overall analysis.

## Progress tracking and dark mode

- When a session's final report is saved, its scores are saved too: pronunciation, fluency, grammar,
  CEFR level, argument scores, words per minute, fillers per minute and long pauses. The final report
  shows how each one changed since your previous session. **Progress** shows score tiles for your
  latest session, charts of your language and argument scores across all sessions, and a table of
  every session (click a row to open it).
- The final-report prompt asks Gemini to put the whole report in **one code block**, so its copy
  button copies everything at once. The scores come from a hidden line at the end of that block.
  If that line is missing, they come from the report's tables, or else from the per-turn averages.
- The **moon / sun** button in the top bar switches between dark and light mode. The first time, it follows your Windows setting.

## Cost and privacy

- **Manual mode** uses Gemini through your own Google account in AI Studio or the Gemini app, under
  their normal terms and free limits. Like the free API, free AI Studio / Gemini app chats may be used by
  Google to improve its products (in the Gemini app you can turn off *Gemini Apps Activity*).
- **Automatic mode**: Gemini runs on *your own* API key, tied to your Google account. The free tier costs nothing,
  but it has per-minute and per-day request limits (see your AI Studio dashboard). On the free tier,
  Google may use what you send, including your recordings, to improve its products. If that matters
  to you, enable billing on the key (paid-tier data isn't used that way).
- **Voices (edge-tts)** are free and need no account. They use Microsoft Edge's online read-aloud
  service (unofficial, so it could change).
- Everything else runs locally on your PC.

## What is measured and what is judged

- **Measured in code** from your waveform: duration, words per minute, long pauses (≥ 1 s),
  longest pause, and speaking-time ratio. These are real numbers.
- **Judged by Gemini**, which listens to the audio itself (not just a transcript): mispronunciations,
  word stress, intonation, fillers, grammar, and the percentage scores. Gemini judges the way a
  skilled listener would. It is not a phonetics lab, so it can miss subtle errors and occasionally
  flag one that isn't there. Each note is tagged `high` or `medium` confidence. Scores can move
  by a few points between runs, so watch the trend across sessions rather than any single number.
  `gemini-2.5-pro` (Settings) listens more carefully than `flash`, but it is slower.

Every clip is converted in the browser to 16 kHz mono WAV before upload. This is a format Gemini
reliably accepts, and it keeps uploads small (about 2 MB per minute).

## Running from source

```powershell
git clone https://github.com/H1potenus/ai-debate-coach.git
cd ai-debate-coach
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
copy .env.example .env      # then put your GEMINI_API_KEY in .env (or use the Settings dialog)
.\.venv\Scripts\uvicorn backend.main:app --port 8765
```

Open <http://127.0.0.1:8765>. Alternatively, run `.\.venv\Scripts\python run.py` to start the server
and open the browser automatically. When running from source, data goes to `ai-debate-coach\data\` (ignored by git).

## Rebuilding the .exe

```powershell
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```

This produces `dist\AIDebateCoach.exe`: a single ~35 MB file with the app icon. The target PC doesn't need Python.

## Project layout

```
backend/
  main.py         FastAPI routes: sessions, turns, final report, export, TTS, settings
  ai_coach.py     Gemini prompts, structured JSON schema, measured metrics, final audit
  tts_service.py  edge-tts neural voices with an on-disk cache
  storage.py      SQLite sessions and turns
  config.py       paths (source vs .exe), .env loading, settings
  md.py           safe markdown-to-HTML for the final report
frontend/
  index.html      one-screen layout and icon set
  styles.css      light and dark theme (no external CSS)
  logo.svg        app logo (favicon and top bar)
  app.js          recorder, WAV conversion and pause analysis, timeline, feedback panel, progress charts
run.py            desktop launcher (the .exe entry point)
build_exe.ps1     PyInstaller build
tools/make_icon.py  draws assets/icon.ico from the logo design
```

## Troubleshooting

- **"Gemini rejected the API key"**: open Settings and click **Test connection**, which shows Google's exact
  error. Keys starting with `AQ.` are Google's normal format since May 2026 and do work. If one is refused
  (`ACCESS_TOKEN_TYPE_UNSUPPORTED`), copy it again in full, or delete it in AI Studio and create a new one.
- **"Model … not found"**: Google retires model names over time. Enter a current audio-capable
  Gemini model in Settings.
- **"Rate limit / quota reached"**: the free tier has per-minute limits. Wait a minute.
- **No partner voice**: edge-tts needs internet. The text reply still appears.
- **Microphone blocked**: allow the mic for `127.0.0.1` in your browser's site settings.

## License

[MIT](LICENSE)
