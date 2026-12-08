/* DebateCoach - frontend (vanilla JS, no external libraries) */
"use strict";

const $ = (id) => document.getElementById(id);
const state = {
  config: null,
  session: null,
  selectedTurn: "all", // "all" or a turn idx shown in the feedback panel
  tab: "ideas",
  pending: null, // recorded/uploaded audio waiting to be sent: { blob, filename, timing, url }
  recorder: null,
  recChunks: [],
  recStart: 0,
  recTimer: null,
  busy: false,
  mode: localStorage.getItem("mode") || "manual", // "manual" (copy-paste) or "auto" (API key)
  finalPrompt: null, // manual-mode final report prompt being worked on
  manualKey: null,
  progress: null,
  lastTopic: -1,
};

const PHASES = ["Present", "Counter", "Debate", "Report"];
const TOPICS = [
  "Remote work does more harm than good to early-career professionals.",
  "Universities should replace exams with long-term projects.",
  "Social media platforms should be legally responsible for misinformation.",
  "Cities should ban private cars from their centres.",
  "AI tutors will make human language teachers unnecessary.",
  "Homework should be abolished in primary schools.",
  "Governments should introduce a four-day working week.",
  "Tourism does more harm than good to historic cities.",
  "Voting should be compulsory.",
  "Children under 14 should not own smartphones.",
  "Space exploration is a waste of public money.",
  "University education should be free for everyone.",
  "Influencers should be regulated like advertisers.",
  "Animal testing should be banned completely.",
  "Fast fashion should be taxed heavily.",
  "Learning a second language should be optional at school.",
  "Professional athletes are overpaid.",
  "Nuclear power is the best answer to climate change.",
];

// ------------------------------------------------------------------ utils
const ico = (name, cls = "") => `<svg class="ico ${cls}"><use href="#i-${name}"/></svg>`;
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function toast(msg, kind = "error") {
  const t = $("toast");
  t.className = "toast " + kind;
  t.textContent = msg;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), kind === "error" ? 7000 : 3000);
}
async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let detail = res.statusText;
    try { const j = await res.json(); detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch (_) {}
    throw new Error(detail || `HTTP ${res.status}`);
  }
  return res.json();
}
function fmtTime(sec) {
  sec = Math.round(sec || 0);
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
}
const shortDate = (iso) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
const voice = () => state.session?.voice || state.config?.default_voice || "en-US-AndrewNeural";
const show = (id, on) => $(id).classList.toggle("hidden", !on);

// ------------------------------------------------------------------ TTS playback
const ttsAudio = new Audio();
function speak(text, rate = "+0%") {
  if (!text) return;
  ttsAudio.pause();
  ttsAudio.src = `/api/tts?${new URLSearchParams({ text, voice: voice(), rate })}`;
  ttsAudio.play().catch(() => toast("Couldn't play audio. The voice needs an internet connection."));
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-speak]");
  if (b) { e.stopPropagation(); speak(b.dataset.speak, b.dataset.rate || "+0%"); }
});

// ------------------------------------------------------------------ audio preparation
// Decode any browser-playable audio, measure timing from the waveform,
// and re-encode as 16 kHz mono WAV (a format Gemini reliably accepts).
async function prepareAudio(blob, filename) {
  try {
    const buf = await blob.arrayBuffer();
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const audio = await ctx.decodeAudioData(buf.slice(0));
    ctx.close();
    const timing = analyzeTiming(audio);
    const wav = await toWav16k(audio);
    const base = (filename || "recording").replace(/\.[^.]+$/, "");
    return { blob: wav, filename: `${base}.wav`, timing };
  } catch (err) {
    console.warn("Could not decode audio in browser; sending original file.", err);
    return { blob, filename: filename || "recording.webm", timing: {} };
  }
}
function mixToMono(audio) {
  const n = audio.length, ch = audio.numberOfChannels;
  if (ch === 1) return audio.getChannelData(0);
  const out = new Float32Array(n);
  for (let c = 0; c < ch; c++) { const d = audio.getChannelData(c); for (let i = 0; i < n; i++) out[i] += d[i] / ch; }
  return out;
}
function analyzeTiming(audio) {
  const data = mixToMono(audio);
  const frame = Math.round(audio.sampleRate * 0.03); // 30 ms frames
  const rms = [];
  for (let i = 0; i + frame <= data.length; i += frame) {
    let s = 0;
    for (let j = i; j < i + frame; j++) s += data[j] * data[j];
    rms.push(Math.sqrt(s / frame));
  }
  if (rms.length < 10) return { duration_sec: audio.duration };
  const sorted = [...rms].sort((a, b) => a - b);
  const floor = sorted[Math.floor(sorted.length * 0.1)], peak = sorted[Math.floor(sorted.length * 0.95)];
  const thr = Math.max(0.004, floor + (peak - floor) * 0.12);
  const speech = rms.map((v) => v > thr);
  const first = speech.indexOf(true), last = speech.lastIndexOf(true);
  if (first < 0) return { duration_sec: +audio.duration.toFixed(1), speech_ratio: 0, pause_count: 0, longest_pause_sec: 0 };
  let pauses = 0, longest = 0, run = 0, speechFrames = 0;
  for (let i = first; i <= last; i++) {
    if (speech[i]) {
      speechFrames++;
      if (run) { const sec = run * 0.03; if (sec >= 1.0) pauses++; longest = Math.max(longest, sec); run = 0; }
    } else run++;
  }
  return {
    duration_sec: +audio.duration.toFixed(1),
    active_speaking_window_sec: +((last - first + 1) * 0.03).toFixed(1),
    speech_ratio: +(speechFrames / (last - first + 1)).toFixed(2),
    pause_count: pauses, // silences >= 1.0 s inside the speech
    longest_pause_sec: +longest.toFixed(1),
  };
}
async function toWav16k(audio) {
  const rate = 16000, len = Math.ceil(audio.duration * rate);
  const off = new OfflineAudioContext(1, len, rate);
  const src = off.createBufferSource();
  src.buffer = audio; src.connect(off.destination); src.start();
  const pcm = (await off.startRendering()).getChannelData(0);
  const buffer = new ArrayBuffer(44 + pcm.length * 2), v = new DataView(buffer);
  const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  w(0, "RIFF"); v.setUint32(4, 36 + pcm.length * 2, true); w(8, "WAVE");
  w(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  w(36, "data"); v.setUint32(40, pcm.length * 2, true);
  for (let i = 0; i < pcm.length; i++) { const s = Math.max(-1, Math.min(1, pcm[i])); v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true); }
  return new Blob([buffer], { type: "audio/wav" });
}

// ------------------------------------------------------------------ pending audio (recording or upload)
async function setPending(blob, filename) {
  clearPending(false);
  setBusy(true, "Preparing your audio…");
  const prepared = await prepareAudio(blob, filename);
  prepared.url = URL.createObjectURL(prepared.blob);
  state.pending = prepared;
  $("pendingAudio").src = prepared.url;
  const t = prepared.timing;
  $("pendingInfo").textContent = t.duration_sec ? `${fmtTime(t.duration_sec)} · ${t.pause_count ?? 0} long pauses` : "";
  setBusy(false);
  render();
}
function clearPending(rerender = true) {
  if (state.pending?.url) URL.revokeObjectURL(state.pending.url);
  state.pending = null;
  $("pendingAudio").removeAttribute("src");
  if (rerender) render();
}
document.querySelectorAll(".pickFile").forEach((b) => (b.onclick = () => $("fileInput").click()));
$("fileInput").addEventListener("change", (e) => {
  const f = e.target.files[0];
  if (f) setPending(f, f.name);
  e.target.value = "";
});
// Drop an audio file anywhere on the stage.
const stage = document.querySelector(".stage");
stage.addEventListener("dragover", (e) => e.preventDefault());
stage.addEventListener("drop", (e) => {
  e.preventDefault();
  const f = e.dataTransfer.files[0];
  if (f && canTakeAudio()) setPending(f, f.name);
});
$("discardBtn").onclick = () => clearPending();
$("sendBtn").onclick = sendTurn;

// ------------------------------------------------------------------ recording
function isRecording() { return !!state.recorder && state.recorder.state === "recording"; }
async function toggleRecord() {
  if (isRecording()) { state.recorder.stop(); return; }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: false, autoGainControl: true } });
    const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "";
    const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    state.recChunks = [];
    rec.ondataavailable = (e) => e.data.size && state.recChunks.push(e.data);
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      clearInterval(state.recTimer);
      state.recorder = null;
      const blob = new Blob(state.recChunks, { type: rec.mimeType || "audio/webm" });
      await setPending(blob, `recording-${Date.now()}.webm`);
    };
    rec.start(1000);
    state.recorder = rec;
    state.recStart = Date.now();
    state.recTimer = setInterval(renderRecordButtons, 500);
    render();
  } catch (err) {
    toast("Microphone not available: " + err.message);
  }
}
$("recBig").onclick = toggleRecord;
$("recSmall").onclick = toggleRecord;
function renderRecordButtons() {
  const rec = isRecording();
  const time = rec ? fmtTime((Date.now() - state.recStart) / 1000) : "";
  $("recBig").classList.toggle("recording", rec);
  $("recSmall").classList.toggle("recording", rec);
  $("recBigIcon").setAttribute("href", rec ? "#i-stop" : "#i-mic");
  $("recBigLabel").textContent = rec ? `Recording ${time} · tap to stop` : "Tap to record";
  $("recSmallIcon").setAttribute("href", rec ? "#i-stop" : "#i-mic");
  $("recSmallLabel").textContent = rec ? `Stop ${time}` : "Record reply";
}

// ------------------------------------------------------------------ session flow
function handleTurnResult(res) {
  state.session = res.session;
  if (state.selectedTurn !== "all") state.selectedTurn = res.turn.idx;
  render({ autoplayIdx: res.turn.idx });
  if (res.tts_warning) toast(res.tts_warning);
  if (res.user_requested_end) {
    toast("You asked to end the session. Preparing your final report.", "info");
    setTimeout(endSession, 1200);
  }
}

async function sendTurn() {
  if (!state.pending || state.busy) return;
  if (state.mode === "manual") return prepareManual(true);
  if (!state.config?.has_key) { openSettings(); toast("Add your Gemini API key first, or switch to Manual mode."); return; }
  const p = state.pending;
  const fd = new FormData();
  fd.append("file", p.blob, p.filename);
  fd.append("timing", JSON.stringify(p.timing || {}));
  setBusy(true, "Your partner is listening…");
  try {
    const res = await api(`/api/sessions/${state.session.id}/turns`, { method: "POST", body: fd });
    clearPending(false);
    state.busy = false;
    handleTurnResult(res);
  } catch (err) { toast(err.message); }
  finally { setBusy(false); }
}

// ------------------------------------------------------------------ manual mode (copy-paste with Gemini)
async function prepareManual(withAudio) {
  if (state.busy) return;
  const fd = new FormData();
  if (withAudio && state.pending) {
    fd.append("file", state.pending.blob, state.pending.filename);
    fd.append("timing", JSON.stringify(state.pending.timing || {}));
  }
  setBusy(true, "Writing your prompt…");
  try {
    state.session = await api(`/api/sessions/${state.session.id}/manual/prepare`, { method: "POST", body: fd });
    clearPending(false);
  } catch (err) { toast(err.message); }
  finally { setBusy(false); render(); }
}
document.querySelectorAll(".promptOnly").forEach((b) => (b.onclick = () => prepareManual(false)));

function manualActive() {
  const s = state.session;
  return !!state.finalPrompt || !!(s?.pending && s.phase < 4);
}
function renderManual() {
  const s = state.session;
  if (!manualActive()) { state.manualKey = null; return; }
  const isFinal = !!state.finalPrompt;
  const prompt = isFinal ? state.finalPrompt : s.pending.prompt;
  const key = (isFinal ? "final:" : "turn:") + prompt.length + ":" + (s.pending?.audio_file || "");
  if (key !== state.manualKey) {
    $("replyText").value = "";
    $("copyPromptBtn").classList.remove("done");
    state.manualKey = key;
  }
  const n = s.turns.length + 1;
  const dl = $("downloadAudioBtn");
  if (isFinal) {
    $("manualTitle").textContent = "Get your final report";
    dl.classList.add("disabled"); dl.removeAttribute("href");
    $("audioHint").textContent = "Not needed for the report";
    $("replyText").placeholder = "4 · Paste Gemini's report here (use the copy icon on its code block)";
    $("submitLabel").textContent = "Save report";
  } else {
    $("manualTitle").textContent = `Turn ${n} · send it to Gemini`;
    if (s.pending.audio_file) {
      const ext = s.pending.audio_file.slice(s.pending.audio_file.lastIndexOf("."));
      dl.href = `/media/audio/${encodeURIComponent(s.pending.audio_file)}`;
      dl.setAttribute("download", `debate-turn-${n}${ext}`);
      dl.classList.remove("disabled");
      $("audioHint").textContent = "Attach it in Gemini (+)";
    } else {
      dl.classList.add("disabled"); dl.removeAttribute("href");
      $("audioHint").textContent = "Record it inside Gemini";
    }
    $("replyText").placeholder = "4 · Paste Gemini's reply here";
    $("submitLabel").textContent = "Add";
  }
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (_) {
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select();
    document.execCommand("copy"); ta.remove();
  }
}
$("copyPromptBtn").onclick = async () => {
  await copyText(state.finalPrompt || state.session.pending.prompt);
  $("copyPromptBtn").classList.add("done");
  $("copyHint").textContent = "Copied ✓";
  setTimeout(() => ($("copyHint").textContent = "Puts it on your clipboard"), 2500);
};
$("manualCancelBtn").onclick = async () => {
  if (state.finalPrompt) { state.finalPrompt = null; render(); return; }
  if (!confirm("Cancel this turn? Its prompt and saved audio will be discarded.")) return;
  try { state.session = await api(`/api/sessions/${state.session.id}/manual`, { method: "DELETE" }); render(); }
  catch (err) { toast(err.message); }
};
$("submitReplyBtn").onclick = async () => {
  const text = $("replyText").value.trim();
  if (!text) { toast("Paste Gemini's reply first."); return; }
  const isFinal = !!state.finalPrompt;
  setBusy(true, isFinal ? "Saving your report…" : "Reading the reply and preparing your partner's voice…");
  try {
    if (isFinal) {
      state.session = await api(`/api/sessions/${state.session.id}/manual/final`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
      });
      state.finalPrompt = null;
      state.busy = false;
      render();
      scrollToReport();
    } else {
      const res = await api(`/api/sessions/${state.session.id}/manual/complete`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }),
      });
      state.busy = false;
      handleTurnResult(res);
    }
  } catch (err) { toast(err.message); }
  finally { setBusy(false); }
};
const scrollToReport = () => requestAnimationFrame(() => $("finalReport")?.scrollIntoView({ behavior: "smooth", block: "start" }));

async function endSession() {
  if (!state.session?.turns.length) { toast("Record at least one turn first."); return; }
  if (state.busy) return;
  if (state.mode === "manual") {
    try {
      const r = await api(`/api/sessions/${state.session.id}/manual/final-prompt`);
      state.finalPrompt = r.prompt;
      render();
    } catch (err) { toast(err.message); }
    return;
  }
  setBusy(true, "Writing your final report… (20–60 s)");
  try {
    state.session = await api(`/api/sessions/${state.session.id}/final`, { method: "POST" });
    state.busy = false;
    render();
    scrollToReport();
  } catch (err) { toast(err.message); }
  finally { setBusy(false); }
}
$("endBtn").onclick = endSession;

async function newSession() {
  if (state.busy) return;
  if (isRecording()) { state.recorder.onstop = null; state.recorder.stop(); clearInterval(state.recTimer); state.recorder = null; }
  try {
    state.session = await api("/api/sessions", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ voice: localStorage.getItem("voice") || null }),
    });
  } catch (err) { toast(err.message); return; }
  sessionStorage.setItem("sessionId", state.session.id);
  state.selectedTurn = "all";
  state.finalPrompt = null;
  $("topicChip").classList.add("hidden");
  clearPending();
}
$("newBtn").onclick = newSession;
$("doneNewBtn").onclick = newSession;

async function loadSession(id) {
  state.session = await api(`/api/sessions/${id}`);
  state.finalPrompt = null;
  sessionStorage.setItem("sessionId", id);
  state.selectedTurn = "all";
  clearPending();
}

function setBusy(on, text) {
  state.busy = on;
  if (text) $("busyText").textContent = text;
  if (state.session) renderStage();
}

$("voiceSelect").onchange = async (e) => {
  localStorage.setItem("voice", e.target.value);
  if (!state.session) return;
  try {
    state.session = await api(`/api/sessions/${state.session.id}`, {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ voice: e.target.value }),
    });
  } catch (err) { toast(err.message); }
};
$("topicBtn").onclick = () => {
  let i;
  do { i = Math.floor(Math.random() * TOPICS.length); } while (i === state.lastTopic && TOPICS.length > 1);
  state.lastTopic = i;
  $("topicChip").querySelector("span").textContent = TOPICS[i];
  $("topicChip").classList.remove("hidden");
};

// ------------------------------------------------------------------ rendering
function canTakeAudio() {
  const s = state.session;
  return !!s && s.phase < 4 && !state.busy && !manualActive() && !state.pending && !isRecording();
}

function render(opts = {}) {
  const s = state.session;
  if (!s) return;
  $("sessionTitle").textContent = s.turns.length ? s.title : "New debate";
  $("voiceSelect").value = s.voice;
  renderStepper(s.phase);
  renderManual();
  renderStage();
  if (s.turns.length) {
    renderTimeline(opts);
    renderTurnSelect();
    renderXray();
  }
}

function renderStage() {
  const s = state.session;
  const hasTurns = s.turns.length > 0;
  const manual = manualActive();
  const rec = isRecording();
  // Which action bar? (priority order)
  let dock = null;
  if (state.busy) dock = "dockBusy";
  else if (manual) dock = "dockManual";
  else if (state.pending) dock = "dockPreview";
  else if (s.phase === 4) dock = "dockDone";
  else if (hasTurns) dock = "dockIdle";
  ["dockBusy", "dockManual", "dockPreview", "dockDone", "dockIdle"].forEach((d) => show(d, d === dock));
  show("dock", !!dock);
  // First screen vs. the debate.
  show("hero", !hasTurns);
  show("timeline", hasTurns);
  show("xray", hasTurns);
  const heroIdle = !state.busy && !manual && !state.pending;
  show("recBig", heroIdle);
  show("recBigLabel", heroIdle);
  show("heroActions", heroIdle && !rec);
  const [title, sub] = state.busy ? ["One moment…", ""]
    : manual ? ["Send it to Gemini", "Follow steps 1 → 4 below."]
    : state.pending ? ["Ready?", state.mode === "manual" ? "Listen back, then create the prompt." : "Listen back, then send it."]
    : rec ? ["Recording…", "Present your position. Tap again when you're done."]
    : ["Present your topic", "Speak for 1–3 minutes. Your partner will argue back."];
  $("heroTitle").textContent = title;
  $("heroSub").textContent = sub;
  $("heroSub").classList.toggle("hidden", !sub);
  // Mode-dependent bits.
  document.querySelectorAll(".promptOnly").forEach((b) => b.classList.toggle("hidden", state.mode !== "manual"));
  $("sendLabel").textContent = state.mode === "manual" ? "Create prompt" : "Send";
  $("endBtn").disabled = !hasTurns || s.phase === 4 || rec;
  $("exportBtn").href = `/api/sessions/${s.id}/report.md`;
  document.querySelectorAll("#dockIdle .pickFile, #dockIdle .promptOnly").forEach((b) => (b.disabled = rec));
  renderRecordButtons();
}

function renderStepper(phase) {
  $("phaseStepper").innerHTML = PHASES.map((name, i) => {
    const n = i + 1;
    const cls = n === phase ? "now" : n < phase ? "done" : "";
    return `<div class="step ${cls}"><span class="step-num">${n < phase ? "✓" : n}</span><span class="step-label">${name}</span></div>`;
  }).join("");
}

function highlightFillers(text) {
  return esc(text).replace(/\b(um+|uh+|uhm|erm|er|hmm+|ah+|like|you know|I mean|sort of|kind of)\b/gi, '<span class="filler">$1</span>');
}

function renderTimeline({ autoplayIdx } = {}) {
  const s = state.session;
  const tl = $("timeline");
  let html = "";
  for (const t of s.turns) {
    const m = t.metrics || {};
    const chips = [
      m.duration_sec ? fmtTime(m.duration_sec) : null,
      m.wpm ? `${m.wpm} wpm` : null,
      `${Math.max(m.ai_filler_count || 0, m.hesitation_fillers || 0)} fillers`,
      m.pause_count != null && m.duration_sec ? `${m.pause_count} long pauses` : null,
    ].filter(Boolean);
    const idea = t.feedback?.content_analysis?.main_idea;
    html += `
      <div class="msg msg-user ${state.selectedTurn === t.idx ? "selected" : ""}" data-turn="${t.idx}">
        <div class="msg-head"><span class="badge">You · ${t.idx + 1}</span><span class="grow"></span><span class="faint small">Feedback →</span></div>
        ${t.audio_file ? `<audio controls preload="none" src="/media/audio/${encodeURIComponent(t.audio_file)}"></audio>` : ""}
        <p class="msg-text">${highlightFillers(t.transcript)}</p>
        ${idea ? `<div class="idea">${ico("bulb")}<span>${esc(idea)}</span></div>` : ""}
        <div class="chips">${chips.map((c) => `<span class="chip">${c}</span>`).join("")}</div>
      </div>
      <div class="msg msg-ai">
        <div class="msg-head"><span class="badge">Partner</span><span class="grow"></span>
          ${t.reply_audio ? "" : `<button class="btn btn-sm" data-speak="${esc(t.reply_text)}">${ico("speaker")}Listen</button>`}</div>
        ${t.reply_audio ? `<audio class="replyAudio" data-idx="${t.idx}" controls preload="none" src="/media/tts/${encodeURIComponent(t.reply_audio)}"></audio>` : ""}
        <p class="msg-text">${esc(t.reply_text)}</p>
      </div>`;
  }
  if (s.final_report_html) {
    html += `
      <div id="finalReport" class="card report-card">
        <div class="row"><span class="badge">Final report</span><span class="grow"></span>
          <a class="btn btn-sm" href="/api/sessions/${s.id}/report.md">${ico("download")}Export</a></div>
        <div id="finalCompare"></div>
        <div class="report">${s.final_report_html}</div>
      </div>`;
  }
  tl.innerHTML = html;
  tl.querySelectorAll(".msg-user").forEach((el) =>
    el.addEventListener("click", (e) => {
      if (e.target.closest("audio,button")) return;
      selectTurn(state.selectedTurn === +el.dataset.turn ? "all" : +el.dataset.turn);
    })
  );
  if (autoplayIdx != null) tl.querySelector(`.replyAudio[data-idx="${autoplayIdx}"]`)?.play().catch(() => {});
  if (s.final_report_html) { addReportSpeakers(tl.querySelector(".report")); renderFinalCompare(s); }
  else tl.scrollTop = tl.scrollHeight;
}

// Final report: add listen buttons to the word column of the pronunciation table(s).
function addReportSpeakers(root) {
  if (!root) return;
  root.querySelectorAll("table").forEach((table) => {
    let h = table.previousElementSibling;
    while (h && !/^H[1-6]$/.test(h.tagName)) h = h.previousElementSibling;
    if (!/pronunc|stress/i.test(h?.textContent || "")) return;
    const heads = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim().toLowerCase());
    const col = Math.max(0, heads.findIndex((x) => /^(word|phrase|sound)/.test(x)));
    table.querySelectorAll("tbody tr").forEach((tr) => {
      const cell = tr.children[col];
      const word = cell?.textContent.replace(/[*_`"“”]/g, "").replace(/\(.*?\)|\/.*?\//g, "").trim();
      if (!word || word.length > 60) return;
      const say = document.createElement("div");
      say.className = "say";
      say.innerHTML = speakBtns(word);
      cell.appendChild(say);
    });
  });
}

function renderTurnSelect() {
  const s = state.session;
  $("turnSelect").innerHTML = `<option value="all">All turns</option>` +
    s.turns.map((t) => `<option value="${t.idx}">Turn ${t.idx + 1}</option>`).join("");
  $("turnSelect").value = String(state.selectedTurn);
}
function selectTurn(v) {
  state.selectedTurn = v;
  document.querySelectorAll("#timeline .msg-user").forEach((c) => c.classList.toggle("selected", +c.dataset.turn === v));
  renderTurnSelect();
  renderXray();
}
$("turnSelect").onchange = (e) => selectTurn(e.target.value === "all" ? "all" : +e.target.value);
document.querySelectorAll(".tab").forEach((b) =>
  b.addEventListener("click", () => {
    state.tab = b.dataset.tab;
    document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
    renderXray();
  })
);

function speakBtns(text) {
  const t = esc(text);
  return `<button class="btn btn-sm btn-icon" title="Listen" data-speak="${t}">${ico("speaker")}</button>
          <button class="btn btn-sm btn-icon" title="Listen slowly" data-speak="${t}" data-rate="-35%">${ico("slow")}</button>`;
}
const emptyNote = (text, icon = "wave") => `<div class="empty">${ico(icon, "ico-xl")}<div>${text}</div></div>`;
const lvl = (v) => (v >= 85 ? "lvl-good" : v >= 70 ? "lvl-ok" : v >= 55 ? "lvl-mid" : "lvl-low");
const avg = (vals) => { const v = vals.filter((x) => typeof x === "number" && x > 0); return v.length ? Math.round(v.reduce((a, b) => a + b, 0) / v.length) : null; };
const turnTag = (t, all) => (all ? `<span class="badge">Turn ${t.idx + 1}</span>` : "");

function renderXray() {
  const body = $("xrayBody");
  const turns = state.session?.turns || [];
  const all = state.selectedTurn === "all";
  const sel = all ? turns : turns.filter((x) => x.idx === state.selectedTurn);
  const list = sel.length ? sel : turns.slice(-1);
  const pron = list.flatMap((t) => (t.feedback?.pronunciation_notes || []).map((n) => ({ ...n, t })));
  const phr = list.flatMap((t) => (t.feedback?.grammar_and_phrasing || []).map((n) => ({ ...n, t })));
  const counts = { pron: pron.length, phr: phr.length };
  document.querySelectorAll(".tab").forEach((b) => {
    const base = { ideas: "Ideas", pron: "Pronounce", phr: "Phrasing", deliv: "Delivery" }[b.dataset.tab];
    const n = counts[b.dataset.tab];
    b.innerHTML = n ? `${base}<span class="tab-n">${n}</span>` : base;
  });
  if (!list.length) { body.innerHTML = emptyNote("Feedback appears here after your first turn."); return; }
  const what = all ? "these turns" : "this turn";

  if (state.tab === "ideas") {
    const score = (label, v) => `<div class="score"><b class="${v ? lvl(v) : ""}">${v || "–"}</b><span>${label}</span></div>`;
    const scores4 = (sc) => `<div class="scores4">${score("Argument", sc.argument_strength)}${score("Relevance", sc.relevance)}${score("Structure", sc.structure)}${score("Persuasion", sc.persuasiveness)}</div>`;
    const sec = (title, text) => (text ? `<div><div class="card-title">${title}</div><div>${esc(text)}</div></div>` : "");
    const items = (arr, mark) => (arr || []).map((x) => `<li><span>${mark}</span><span>${esc(x)}</span></li>`).join("");
    const withIdeas = list.filter((t) => t.feedback?.content_analysis);
    if (!withIdeas.length) { body.innerHTML = emptyNote(`No idea analysis for ${what}.`); return; }
    if (all) {
      const key = (k) => avg(withIdeas.map((t) => t.feedback.content_analysis.scores?.[k]));
      body.innerHTML = `
        <div class="card-title" style="margin:0">Average of ${withIdeas.length} turn${withIdeas.length > 1 ? "s" : ""}</div>
        ${scores4({ argument_strength: key("argument_strength"), relevance: key("relevance"), structure: key("structure"), persuasiveness: key("persuasiveness") })}
        ${withIdeas.map((t) => {
          const c = t.feedback.content_analysis;
          return `<div class="card turn-card" data-goto="${t.idx}" title="Open this turn">
            <div class="row" style="margin-bottom:6px">${turnTag(t, true)}<span class="grow"></span><span class="small faint">${[c.scores?.argument_strength, c.scores?.persuasiveness].some(Boolean) ? `Arg ${c.scores?.argument_strength ?? "–"} · Pers ${c.scores?.persuasiveness ?? "–"}` : ""}</span></div>
            <div style="font-weight:600">${esc(c.main_idea)}</div>
            ${c.overall_comment ? `<div class="small muted" style="margin-top:6px">${esc(c.overall_comment)}</div>` : ""}
            ${c.strengths?.length || c.to_improve?.length ? `<ul class="list" style="margin-top:8px">${items(c.strengths, "✓")}${items(c.to_improve, "→")}</ul>` : ""}
          </div>`;
        }).join("")}`;
      body.querySelectorAll("[data-goto]").forEach((el) => (el.onclick = () => selectTurn(+el.dataset.goto)));
      return;
    }
    const t = withIdeas[0], c = t.feedback.content_analysis;
    body.innerHTML = `
      <div class="card hero-card"><div class="card-title">Main idea</div><div style="font-weight:600;font-size:15px">${esc(c.main_idea)}</div></div>
      ${scores4(c.scores || {})}
      ${c.overall_comment ? `<div class="card"><div class="card-title">Coach</div>${esc(c.overall_comment)}</div>` : ""}
      ${c.strengths?.length ? `<div class="card good-card"><div class="card-title">What worked</div><ul class="list">${items(c.strengths, "✓")}</ul></div>` : ""}
      ${c.to_improve?.length ? `<div class="card bad-card"><div class="card-title">To improve</div><ul class="list">${items(c.to_improve, "→")}</ul></div>` : ""}
      ${c.stronger_version_tip ? `<div class="card warn-card"><div class="card-title">Make it stronger</div>${esc(c.stronger_version_tip)}</div>` : ""}
      ${(c.context_fit || c.structure || c.evidence_and_reasoning || c.delivery_effectiveness) ? `<div class="card" style="display:flex;flex-direction:column;gap:10px">
        ${sec(t.user_phase === 1 ? "Framing" : "Answered the counter-arguments?", c.context_fit)}
        ${sec("Structure", c.structure)}${sec("Evidence & reasoning", c.evidence_and_reasoning)}${sec("How well you told it", c.delivery_effectiveness)}</div>` : ""}`;
  } else if (state.tab === "pron") {
    body.innerHTML = pron.length ? pron.map((n) => `
      <div class="card">
        <div class="row"><span class="word">${esc(n.word)}</span>${speakBtns(n.word)}<span class="grow"></span>${turnTag(n.t, all)}<span class="conf ${n.confidence === "high" ? "high" : ""}">${esc(n.confidence || "")}</span></div>
        <div class="stress">${esc(n.phonetic_stress)}</div>
        ${n.user_issue ? `<div style="margin-top:8px"><span class="faint">Heard:</span> ${esc(n.user_issue)}</div>` : ""}
        ${n.tip ? `<div style="margin-top:4px"><span class="faint">Tip:</span> ${esc(n.tip)}</div>` : ""}
      </div>`).join("") : emptyNote(`No clear pronunciation errors in ${what}. 🎉`, "check");
  } else if (state.tab === "phr") {
    body.innerHTML = phr.length ? phr.map((n) => `
      <div class="card">
        <div class="row" style="margin-bottom:6px"><span class="badge">${esc(n.issue_type || "Phrasing")}</span><span class="grow"></span>${turnTag(n.t, all)}</div>
        <div class="strike">${esc(n.original)}</div>
        <div class="row" style="margin-top:6px;align-items:flex-start"><div class="upgrade grow">${esc(n.c1_upgrade)}</div>${speakBtns(n.c1_upgrade)}</div>
        ${n.explanation ? `<div class="small muted" style="margin-top:6px">${esc(n.explanation)}</div>` : ""}
      </div>`).join("") : emptyNote(`No phrasing upgrades for ${what}.`, "check");
  } else {
    const ms = list.map((t) => t.metrics || {});
    const as = ms.map((m) => m.assessment || {});
    const sum = (k) => ms.reduce((a, m) => a + (m[k] || 0), 0);
    const timed = ms.filter((m) => m.duration_sec);
    const dur = sum("duration_sec"), words = sum("word_count");
    const m = all ? {
      duration_sec: dur || null,
      wpm: avg(ms.map((x) => x.wpm)),
      word_count: words || null,
      pause_count: timed.length ? timed.reduce((a, x) => a + (x.pause_count || 0), 0) : null,
      longest_pause_sec: Math.max(0, ...ms.map((x) => x.longest_pause_sec || 0)) || null,
      speech_ratio: avg(ms.map((x) => (x.speech_ratio ? x.speech_ratio * 100 : null))) / 100 || null,
    } : ms[0];
    const a = all ? {
      pronunciation_clarity: avg(as.map((x) => x.pronunciation_clarity)),
      fluency: avg(as.map((x) => x.fluency)),
      grammar_accuracy: avg(as.map((x) => x.grammar_accuracy)),
      cefr_estimate: [...as].reverse().find((x) => x.cefr_estimate)?.cefr_estimate,
      filler_words: as.flatMap((x) => x.filler_words || []),
    } : as[0];
    const fillers = {};
    (a.filler_words || []).forEach((f) => { const k = f.toLowerCase(); fillers[k] = (fillers[k] || 0) + 1; });
    const bar = (label, v) => `<div><div class="row"><span>${label}</span><span class="grow"></span><b>${v ?? "–"}</b></div>
      <div class="bar"><i style="width:${Math.max(0, Math.min(100, v || 0))}%"></i></div></div>`;
    const stat = (label, v) => `<div class="stat"><b>${v ?? "–"}</b><span>${label}</span></div>`;
    body.innerHTML = `
      <div class="card"><div class="card-title">Measured${all ? ` · ${list.length} turns` : ""}</div><div class="stats3">
        ${stat(all ? "Total time" : "Duration", m.duration_sec ? fmtTime(m.duration_sec) : null)}${stat(all ? "Avg words/min" : "Words/min", m.wpm)}${stat("Words", m.word_count)}
        ${stat("Long pauses", m.duration_sec ? m.pause_count : null)}${stat("Longest", m.longest_pause_sec ? m.longest_pause_sec + " s" : null)}
        ${stat("Speaking", m.speech_ratio ? Math.round(m.speech_ratio * 100) + "%" : null)}</div></div>
      <div class="card" style="display:flex;flex-direction:column;gap:10px">
        <div class="row"><div class="card-title" style="margin:0">AI estimate${all ? " · average" : ""}</div><span class="grow"></span><span class="badge">${esc(a.cefr_estimate || "–")}</span></div>
        ${bar("Pronunciation", a.pronunciation_clarity)}${bar("Fluency", a.fluency)}${bar("Grammar", a.grammar_accuracy)}
        ${!all && a.intonation_note ? `<div class="small muted">${esc(a.intonation_note)}</div>` : ""}
        ${!all && a.audio_quality_ok === false ? `<div class="card warn-card small">Audio quality made pronunciation hard to judge.</div>` : ""}
      </div>
      <div class="card"><div class="card-title">Fillers (${(a.filler_words || []).length})</div>
        <div class="chips" style="margin:0">${Object.entries(fillers).sort((x, y) => y[1] - x[1]).map(([f, n]) => `<span class="filler">${esc(f)}${n > 1 ? ` ×${n}` : ""}</span>`).join(" ") || '<span class="muted">None 🎉</span>'}</div></div>`;
  }
}

// ------------------------------------------------------------------ modals
const MODALS = ["settingsModal", "historyModal", "helpModal", "progressModal"];
function openModal(id) { $(id).classList.remove("hidden"); }
function closeModal(id) { $(id).classList.add("hidden"); $("chartTip").classList.add("hidden"); }
document.querySelectorAll("[data-close]").forEach((b) => (b.onclick = () => closeModal(b.dataset.close)));
MODALS.forEach((id) => $(id).addEventListener("click", (e) => { if (e.target.id === id) closeModal(id); }));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") MODALS.forEach(closeModal); });
$("helpBtn").onclick = () => openModal("helpModal");

// Settings
function openSettings() {
  const c = state.config;
  $("apiKeyInput").value = "";
  $("keyStatus").textContent = c.has_key ? `Saved key ${c.key_hint}. Leave empty to keep it.` : "No key saved.";
  $("keyStatus").className = "small " + (c.has_key ? "muted" : "faint");
  $("modelInput").value = c.model;
  $("dataDir").textContent = `Your data: ${c.data_dir}`;
  $("testResult").classList.add("hidden");
  document.querySelectorAll('input[name="mode"]').forEach((r) => (r.checked = r.value === state.mode));
  show("apiSection", state.mode === "auto");
  openModal("settingsModal");
}
$("settingsBtn").onclick = openSettings;
document.querySelectorAll('input[name="mode"]').forEach((r) =>
  r.addEventListener("change", () => {
    state.mode = r.value;
    localStorage.setItem("mode", state.mode);
    show("apiSection", state.mode === "auto");
    if (state.session) render();
  })
);
async function saveSettings() {
  state.config = await api("/api/config", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ api_key: $("apiKeyInput").value || null, model: $("modelInput").value || null }),
  });
  $("apiKeyInput").value = "";
  $("keyStatus").textContent = state.config.has_key ? `Saved key ${state.config.key_hint}.` : "No key saved.";
}
async function testConnection() {
  const box = $("testResult");
  box.className = "note note-info";
  box.textContent = "Testing…";
  const r = await api("/api/config/test", { method: "POST" });
  if (r.key_ok && r.model_ok) { box.className = "note note-ok"; box.textContent = `✓ Works. ${r.model} replied.`; return; }
  box.className = "note note-bad";
  box.innerHTML = esc(r.error || "Unknown problem.") + (r.key_ok && r.available_models?.length
    ? `<div style="margin-top:8px" class="chips">${r.available_models.slice(0, 10).map((m) => `<button class="btn btn-sm" data-model="${esc(m)}">${esc(m)}</button>`).join("")}</div>` : "");
  box.querySelectorAll("[data-model]").forEach((b) => (b.onclick = async () => { $("modelInput").value = b.dataset.model; await saveSettings(); await testConnection(); }));
}
$("saveSettingsBtn").onclick = async () => { try { await saveSettings(); if (state.config.has_key) await testConnection(); } catch (err) { toast(err.message); } };
$("testBtn").onclick = async () => { try { await testConnection(); } catch (err) { toast(err.message); } };

// History
async function openHistory() {
  let list;
  try { list = await api("/api/sessions"); } catch (err) { toast(err.message); return; }
  $("historyList").innerHTML = list.length ? list.map((s) => `
    <div class="history-item">
      <button class="grow" data-load="${s.id}">
        <div class="title">${esc(s.title)}</div>
        <div class="small faint">${esc(new Date(s.created_at).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }))} · ${s.turn_count} turns${s.phase === 4 ? " · report ✓" : ""}</div>
      </button>
      <button class="btn btn-sm btn-icon btn-ghost" title="Delete" data-del="${s.id}">${ico("trash")}</button>
    </div>`).join("") : emptyNote("No debates yet.", "history");
  $("historyList").querySelectorAll("[data-load]").forEach((b) => (b.onclick = async () => { closeModal("historyModal"); await loadSession(b.dataset.load); }));
  $("historyList").querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Delete this debate and its recordings? This can't be undone.")) return;
    await api(`/api/sessions/${b.dataset.del}`, { method: "DELETE" });
    if (b.dataset.del === state.session?.id) await newSession();
    openHistory();
  }));
  openModal("historyModal");
}
$("historyBtn").onclick = openHistory;

// ------------------------------------------------------------------ dark mode
function syncThemeButton() {
  const dark = document.documentElement.classList.contains("dark");
  $("themeBtn").querySelector("use").setAttribute("href", dark ? "#i-sun" : "#i-moon");
  $("themeBtn").title = dark ? "Light mode" : "Dark mode";
}
$("themeBtn").onclick = () => {
  const dark = document.documentElement.classList.toggle("dark");
  localStorage.setItem("theme", dark ? "dark" : "light");
  syncThemeButton();
  if (!$("progressModal").classList.contains("hidden") && state.progress) renderProgress(state.progress);
};
syncThemeButton();

// ------------------------------------------------------------------ progress (saved session scores)
const LANG_SERIES = [
  { key: "pronunciation", label: "Pronunciation", color: "--s1" },
  { key: "fluency", label: "Fluency", color: "--s2" },
  { key: "grammar", label: "Grammar", color: "--s3" },
];
const ARG_SERIES = [
  { key: "argument_strength", label: "Argument", color: "--s1" },
  { key: "relevance", label: "Relevance", color: "--s2" },
  { key: "structure", label: "Structure", color: "--s3" },
  { key: "persuasiveness", label: "Persuasion", color: "--s4" },
];

function deltaHtml(cur, prev, goodDir = 1) {
  if (cur == null || prev == null) return `<span style="color:var(--ink-2)">first session</span>`;
  const d = Math.round((cur - prev) * 10) / 10;
  if (d === 0) return `<span style="color:var(--ink-2)">same as last</span>`;
  const good = goodDir === 0 ? null : (d > 0) === (goodDir > 0);
  const color = good === null ? "var(--ink-2)" : good ? "var(--up-good)" : "var(--down-bad)";
  return `<span style="color:${color}">${d > 0 ? "▲" : "▼"} ${Math.abs(d)} vs last</span>`;
}
const tile = (label, value, delta) => `<div class="tile"><div class="l">${esc(label)}</div><div class="v">${value ?? "–"}</div><div class="d">${delta}</div></div>`;

function lineChart(rows, series, title, subtitle) {
  const card = document.createElement("div");
  card.className = "card";
  const h = document.createElement("div");
  h.innerHTML = `<div style="font-weight:700"></div><div class="small faint"></div>`;
  h.children[0].textContent = title;
  h.children[1].textContent = subtitle;
  card.appendChild(h);
  const legend = document.createElement("div");
  legend.className = "legend";
  for (const s of series) {
    const item = document.createElement("span");
    item.innerHTML = `<svg width="16" height="4"><line x1="1" y1="2" x2="15" y2="2" stroke="var(${s.color})" stroke-width="2" stroke-linecap="round"/></svg>`;
    item.appendChild(document.createTextNode(s.label));
    legend.appendChild(item);
  }
  card.appendChild(legend);
  const wrap = document.createElement("div");
  wrap.style.marginTop = "6px";
  card.appendChild(wrap);
  card._draw = () => drawLines(wrap, rows, series);
  return card;
}

function drawLines(wrap, rows, series) {
  const W = Math.max(280, wrap.clientWidth), H = 220;
  const m = { l: 34, r: 40, t: 12, b: 28 };
  const pw = W - m.l - m.r, ph = H - m.t - m.b;
  const vals = rows.flatMap((r) => series.map((s) => r[s.key])).filter((v) => v != null);
  const lo = Math.max(0, Math.floor((Math.min(...vals, 100) - 10) / 10) * 10);
  const x = (i) => (rows.length === 1 ? m.l + pw / 2 : m.l + (i * pw) / (rows.length - 1));
  const y = (v) => m.t + (1 - (v - lo) / (100 - lo)) * ph;
  const NS = "http://www.w3.org/2000/svg";
  const el = (tag, attrs, parent) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); parent?.appendChild(e); return e; };
  wrap.innerHTML = "";
  const svg = el("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, tabindex: 0, role: "img",
    "aria-label": `${series.map((s) => s.label).join(", ")} across ${rows.length} sessions. Arrow keys read values; the table lists every value.` }, wrap);
  svg.style.outline = "none";
  const step = 100 - lo > 50 ? 20 : 10;
  for (let v = lo; v <= 100; v += step) {
    el("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v), stroke: v === lo ? "var(--axis)" : "var(--grid)", "stroke-width": 1 }, svg);
    el("text", { x: m.l - 8, y: y(v) + 3.5, "text-anchor": "end", "font-size": 11, fill: "var(--ink-2)", style: "font-variant-numeric: tabular-nums" }, svg).textContent = v;
  }
  const every = Math.ceil(rows.length / Math.max(1, Math.floor(pw / 56)));
  rows.forEach((r, i) => {
    if (i % every !== 0 && i !== rows.length - 1) return;
    el("text", { x: x(i), y: H - 8, "text-anchor": "middle", "font-size": 11, fill: "var(--ink-2)" }, svg).textContent = shortDate(r.date);
  });
  for (const s of series) {
    let d = "", pen = false;
    rows.forEach((r, i) => {
      const v = r[s.key];
      if (v == null) { pen = false; return; }
      d += `${pen ? "L" : "M"}${x(i)},${y(v)}`;
      pen = true;
    });
    if (d) el("path", { d, fill: "none", stroke: `var(${s.color})`, "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);
    rows.forEach((r, i) => {
      if (r[s.key] == null) return;
      el("circle", { cx: x(i), cy: y(r[s.key]), r: rows.length > 12 ? 3 : 4, fill: `var(${s.color})`, stroke: "var(--surface-1)", "stroke-width": 2 }, svg);
    });
  }
  const last = rows.length - 1;
  const ends = series.map((s) => ({ v: rows[last][s.key] })).filter((e) => e.v != null).sort((a, b) => y(a.v) - y(b.v));
  if (!ends.some((e, i) => i > 0 && y(e.v) - y(ends[i - 1].v) < 13)) {
    for (const e of ends) el("text", { x: x(last) + 8, y: y(e.v) + 4, "font-size": 11, "font-weight": 600, fill: "var(--ink-1)" }, svg).textContent = e.v;
  }
  const cross = el("line", { y1: m.t, y2: m.t + ph, stroke: "var(--axis)", "stroke-width": 1, visibility: "hidden" }, svg);
  const hit = el("rect", { x: m.l - 10, y: 0, width: pw + 20, height: H, fill: "transparent" }, svg);
  const tip = $("chartTip");
  const showTip = (i, cx, cy) => {
    cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
    const r = rows[i];
    tip.innerHTML = "";
    const head = document.createElement("div");
    head.style.cssText = "color:var(--ink-2);margin-bottom:4px";
    head.textContent = `${shortDate(r.date)} · ${r.title}`;
    tip.appendChild(head);
    for (const s of series) {
      const row = document.createElement("div");
      row.style.cssText = "display:flex;align-items:center;gap:6px";
      row.innerHTML = `<svg width="12" height="4"><line x1="1" y1="2" x2="11" y2="2" stroke="var(${s.color})" stroke-width="2" stroke-linecap="round"/></svg>`;
      const v = document.createElement("b"); v.textContent = r[s.key] ?? "–"; v.style.minWidth = "22px";
      const l = document.createElement("span"); l.textContent = s.label; l.style.color = "var(--ink-2)";
      row.append(v, l);
      tip.appendChild(row);
    }
    tip.classList.remove("hidden");
    const b = tip.getBoundingClientRect();
    tip.style.left = Math.min(window.innerWidth - b.width - 8, cx + 14) + "px";
    tip.style.top = Math.max(8, cy - b.height - 10) + "px";
  };
  const hide = () => { cross.setAttribute("visibility", "hidden"); tip.classList.add("hidden"); };
  const nearest = (px) => { let best = 0; rows.forEach((_, i) => { if (Math.abs(x(i) - px) < Math.abs(x(best) - px)) best = i; }); return best; };
  hit.addEventListener("pointermove", (e) => { const p = svg.getBoundingClientRect(); showTip(nearest(e.clientX - p.left), e.clientX, e.clientY); });
  hit.addEventListener("pointerleave", hide);
  let kb = last;
  const kbShow = () => { const p = svg.getBoundingClientRect(); showTip(kb, p.left + x(kb), p.top + m.t + 20); };
  svg.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    kb = Math.max(0, Math.min(last, kb + (e.key === "ArrowRight" ? 1 : -1)));
    kbShow();
  });
  svg.addEventListener("focus", kbShow);
  svg.addEventListener("blur", hide);
}

function renderProgress(list) {
  const body = $("progressBody");
  $("chartTip").classList.add("hidden");
  if (!list.length) {
    body.innerHTML = emptyNote("Finish a debate with <b>Finish &amp; get report</b>. Its scores will be saved here so you can compare sessions.", "chart");
    return;
  }
  const cur = list[list.length - 1], prev = list[list.length - 2] || {};
  body.innerHTML = `
    <div><div class="card-title">Latest · ${esc(shortDate(cur.date))} · ${esc(cur.title)}</div>
      <div class="tiles">
        ${tile("Pronunciation", cur.pronunciation, deltaHtml(cur.pronunciation, prev.pronunciation))}
        ${tile("Fluency", cur.fluency, deltaHtml(cur.fluency, prev.fluency))}
        ${tile("Grammar", cur.grammar, deltaHtml(cur.grammar, prev.grammar))}
        ${tile("Level", esc(cur.cefr || "–"), prev.cefr ? `<span style="color:var(--ink-2)">last: ${esc(prev.cefr)}</span>` : `<span style="color:var(--ink-2)">first session</span>`)}
        ${tile("Argument", cur.argument_strength, deltaHtml(cur.argument_strength, prev.argument_strength))}
        ${tile("Persuasion", cur.persuasiveness, deltaHtml(cur.persuasiveness, prev.persuasiveness))}
        ${tile("Words / min", cur.wpm, deltaHtml(cur.wpm, prev.wpm, 0))}
        ${tile("Fillers / min", cur.fillers_per_min, deltaHtml(cur.fillers_per_min, prev.fillers_per_min, -1))}
      </div></div>
    <div id="chartGrid" class="charts"></div>
    <div><div class="card-title">All sessions · click to open</div>
      <div class="card" style="padding:0;overflow-x:auto">
        <table class="ptable">
          <thead><tr>${["Date", "Topic", "Pron.", "Fluency", "Grammar", "Level", "Argument", "Relevance", "Structure", "Persuasion", "WPM", "Fillers/min"].map((c) => `<th>${c}</th>`).join("")}</tr></thead>
          <tbody>${[...list].reverse().map((r) => `<tr data-open="${esc(r.id)}">
            <td>${esc(shortDate(r.date))}</td><td style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.title)}</td>
            ${["pronunciation", "fluency", "grammar"].map((k) => `<td>${r[k] ?? "–"}</td>`).join("")}<td>${esc(r.cefr || "–")}</td>
            ${["argument_strength", "relevance", "structure", "persuasiveness", "wpm", "fillers_per_min"].map((k) => `<td>${r[k] ?? "–"}</td>`).join("")}
          </tr>`).join("")}</tbody>
        </table>
      </div>
      <div class="small faint" style="margin-top:6px">Scores are the AI coach's estimates from each final report. Words per minute and fillers are measured from your recordings.</div>
    </div>`;
  const charts = [
    lineChart(list, LANG_SERIES, "Language", "Pronunciation, fluency and grammar (0–100)"),
    lineChart(list, ARG_SERIES, "Argument", "Strength, relevance, structure and persuasion (0–100)"),
  ];
  charts.forEach((c) => $("chartGrid").appendChild(c));
  requestAnimationFrame(() => charts.forEach((c) => c._draw()));
  body.querySelectorAll("[data-open]").forEach((tr) => (tr.onclick = async () => { closeModal("progressModal"); await loadSession(tr.dataset.open); }));
}
async function openProgress() {
  try {
    state.progress = await api("/api/progress");
    openModal("progressModal");
    renderProgress(state.progress);
  } catch (err) { toast(err.message); }
}
$("progressBtn").onclick = openProgress;
$("doneProgressBtn").onclick = openProgress;
window.addEventListener("resize", () => {
  if (!$("progressModal").classList.contains("hidden") && state.progress) renderProgress(state.progress);
});

async function renderFinalCompare(s) {
  const box = $("finalCompare");
  if (!box) return;
  try {
    const list = await api("/api/progress");
    const i = list.findIndex((r) => r.id === s.id);
    const cur = list[i], prev = i > 0 ? list[i - 1] : null;
    if (!cur) return;
    const keys = [["pronunciation", "Pronunciation"], ["fluency", "Fluency"], ["grammar", "Grammar"], ["argument_strength", "Argument"], ["persuasiveness", "Persuasion"]];
    box.innerHTML = `<div class="small faint" style="margin-top:12px">✓ Saved to your progress${prev ? ` · compared with ${esc(shortDate(prev.date))}` : ""}</div>
      <div class="compare">${keys.map(([k, label]) => `<div class="score"><span>${label}</span><b>${cur[k] ?? "–"}</b><div class="small">${deltaHtml(cur[k], prev?.[k])}</div></div>`).join("")}</div>`;
  } catch (_) { /* comparison is optional */ }
}

// ------------------------------------------------------------------ boot
(async function boot() {
  try {
    state.config = await api("/api/config");
    $("voiceSelect").innerHTML = Object.entries(state.config.voices).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
    // Fresh start on every launch (each launch opens a new tab); a page refresh keeps the current debate.
    const current = sessionStorage.getItem("sessionId");
    if (current) {
      try { await loadSession(current); } catch (_) { await newSession(); }
    } else await newSession();
    if (!localStorage.getItem("helpSeen")) { localStorage.setItem("helpSeen", "2"); openModal("helpModal"); }
    else if (state.mode === "auto" && !state.config.has_key) openSettings();
  } catch (err) {
    toast("Couldn't reach the app's local server: " + err.message);
  }
})();
