// Interview recordings card (application page): upload → estimate → one button for the transcript, the review and the
// flow map, which only stops for you to pick your voice. The steps show what is finished and what comes next.
// The debrief itself is read on its own page (debriefs.js); here, one line links to it.
// Nothing is spent before that button; each step shows its estimated cost, then what it actually cost.
import { call, upload } from "../api.js";
import { attempt, confirmSheet, formatDate, h, mount, toast, usd } from "../ui.js";
import { finished, interviewBadge, languageSelect, minutes, processButton, running, STATUS, stepList, total } from "./debriefs.js";

export function recordingsCard(company, info) {
  const root = h("div", { class: "card recordings" });
  let list = [];
  let busy = false;
  const here = location.hash;

  const load = async () => {
    list = await call("recording.list", { company: company.id }).catch(() => list);
    draw();
    if (list.some(running)) {
      setTimeout(() => { if (location.hash === here) load(); }, 8000);  // stops when you leave the page
    }
  };

  // ---------------------------------------------------------------- upload
  const steps = company.process.nodes.filter((n) => !/^rejected|closed/i.test(n.name));
  const stepSelect = h("select", {}, h("option", { value: "" }, "Interview stage…"),
    steps.map((n) => h("option", { value: n.id, selected: n.state === "planned" }, n.name)));
  const fileInput = h("input", { type: "file", accept: "audio/*,video/*,.m4a,.mp3,.wav,.ogg,.opus,.webm,.mp4,.aac,.amr,.3gp" });
  const uploadBtn = h("button", {
    onclick: async () => {
      const file = fileInput.files[0];
      if (!file) return toast("Choose the recording first", true);
      uploadBtn.disabled = true;
      uploadBtn.textContent = "Uploading…";
      try {
        await upload(`/api/recordings/upload?company=${encodeURIComponent(company.id)}&step=${encodeURIComponent(stepSelect.value)}`, file);
        fileInput.value = "";
        toast("Uploaded: check the estimate, then start");
      } catch (e) { toast(e.message, true); }
      uploadBtn.disabled = false;
      uploadBtn.textContent = "Upload";
      load();
    },
  }, "Upload");

  // ------------------------------------------------------- record in the app
  // The microphone records until Stop; then it is uploaded like a file. The screen is kept awake (a phone that
  // locks can pause the recording), and the page warns before closing.
  let recorder = null;
  let startedAt = 0;
  let wakeLock = null;
  const recordLabel = h("span", {}, "🎙 Record");
  const recordBtn = h("button", { class: "record-btn", onclick: () => (recorder ? recorder.stop() : startRecording()) }, recordLabel);
  const tick = () => {
    if (!recorder) return;
    const s = Math.floor((Date.now() - startedAt) / 1000);
    recordLabel.textContent = `■ Stop · ${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    setTimeout(tick, 1000);
  };
  const warnOnLeave = (e) => { e.preventDefault(); e.returnValue = ""; };

  async function startRecording() {
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) return toast("This browser can't record audio", true);
    const ok = await confirmSheet("Keep this page open and the screen on until you tap Stop. Make sure the people you record agree to it.",
      { title: "Record the interview?", ok: "Start recording" });
    if (!ok) return;
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch { return toast("Microphone access was refused", true); }
    const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm", "audio/ogg"].find((t) => MediaRecorder.isTypeSupported(t)) || "";
    const chunks = [];
    recorder = new MediaRecorder(stream, type ? { mimeType: type, audioBitsPerSecond: 64000 } : {});
    recorder.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data); };
    recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      wakeLock?.release().catch(() => {});
      window.removeEventListener("beforeunload", warnOnLeave);
      const mime = recorder.mimeType || type || "audio/webm";
      recorder = null;
      recordLabel.textContent = "Uploading…";
      recordBtn.disabled = true;
      const ext = mime.includes("mp4") ? "m4a" : mime.includes("ogg") ? "ogg" : "webm";
      const file = new File(chunks, `Interview ${new Date().toISOString().slice(0, 16).replace("T", " ").replace(":", "h")}.${ext}`, { type: mime });
      try {
        await upload(`/api/recordings/upload?company=${encodeURIComponent(company.id)}&step=${encodeURIComponent(stepSelect.value)}`, file);
        toast("Recording saved: check the estimate, then start");
      } catch (e) { toast(`${e.message}. The recording was not saved: try again.`, true); }
      recordBtn.disabled = false;
      recordLabel.textContent = "🎙 Record";
      recordBtn.classList.remove("on");
      load();
    };
    recorder.start(10000);  // a chunk every 10 s, so a long recording doesn't sit in one buffer
    startedAt = Date.now();
    recordBtn.classList.add("on");
    window.addEventListener("beforeunload", warnOnLeave);
    try { wakeLock = await navigator.wakeLock?.request("screen"); } catch { wakeLock = null; }
    tick();
  }

  // ------------------------------------------------------------- one recording
  const act = async (fn, msg) => {
    if (busy) return;
    busy = true;
    await attempt(fn, msg);
    busy = false;
    load();
  };

  const header = (r) => h("div", { class: "row" },
    h("b", {}, r.step_name || "Interview"), h("span", { class: "small muted" }, ` · ${r.uploaded_at.slice(0, 10)} · ${minutes(r.duration_s)}`),
    h("span", { class: "spacer" }), h("span", { class: `pill rec-${r.status}` }, STATUS[r.status] || r.status),
    h("button", {
      class: "ghost icon", title: "Delete this recording (audio, debrief, graded answers)",
      onclick: async () => (await confirmSheet("The audio, its debrief and the answers graded from it are deleted.",
        { title: "Delete this recording?", ok: "Delete", danger: true })) && act(() => call("recording.delete", { id: r.id }), "Deleted"),
    }, "🗑"));

  const costLine = (r) => {
    const est = r.estimate_usd || {};
    const spent = r.cost_usd || {};
    const parts = [`Estimate: transcription ${usd(est.transcription)} + review ${usd(est.analysis)} + flow map ${usd(est.flow)}`];
    if (Object.keys(spent).length) parts.push(`spent so far: ${usd(total(spent))}`);
    return h("div", { class: "small muted" }, parts.join(" · "));
  };

  // Start, or go on from the step that is missing or failed. The language can be chosen until the review is written
  const go = (r) => {
    const lang = !r.debrief && languageSelect(r.language);
    const button = processButton(r, () => act(() => call("recording.process", { id: r.id, ...(lang ? { language: lang.value } : {}) }), "Started"));
    return button && h("div", { class: "row" }, lang, button);
  };

  const chooseSpeaker = (r) => [
    h("p", { class: "small" }, "The transcription found these voices. Which one is you? (Our guess is highlighted.)"),
    r.speakers.map((s) => h("div", { class: `speaker ${s.speaker === r.me ? "guess" : ""}` },
      h("div", { class: "row" }, h("b", {}, `Voice ${s.speaker}`), h("span", { class: "small muted" }, ` · ${s.words} words`), h("span", { class: "spacer" }),
        h("button", { class: s.speaker === r.me ? "primary" : "", onclick: () => act(() => call("recording.choose_speaker", { id: r.id, me: s.speaker }), "Writing the review, then the flow map") },
          "This is me")),
      s.samples.map((t) => h("div", { class: "small muted sample", dir: "auto" }, `“${t}”`)))),
    costLine(r)];

  const ready = (r) => h("a", { class: "iv-row", href: `#/debriefs/${r.id}` }, interviewBadge(r),
    h("div", { class: "iv-main" }, h("b", { dir: "auto" }, r.step_name || "Interview"),
      h("div", { class: "small muted" }, [formatDate(r.uploaded_at.slice(0, 10)), minutes(r.duration_s), `${r.debrief.questions.length} questions`].join(" · "))),
    h("span", { class: "small" }, "Open the debrief"), h("span", { class: "chev", "aria-hidden": "true" }, "›"));

  const progress = (r) => [stepList(r),
    r.status === "choose_speaker" && chooseSpeaker(r),
    (r.status === "error" || r.flow_status === "error") && [h("div", { class: "result warn card" }, r.status === "error" ? r.error : r.flow_error),
      h("p", { class: "small muted" }, "What is finished is saved: Retry only does the rest.")],
    r.status !== "choose_speaker" && costLine(r), go(r)];

  const recording = (r) => r.status === "done" && r.debrief
    ? [ready(r), !finished(r) && h("div", { class: "recording after-ready" }, progress(r))]
    : h("div", { class: "recording" }, header(r), progress(r));

  function draw() {
    mount(root,
      h("div", { class: "row" }, h("h2", { style: "margin:0" }, "Interview recordings")),
      h("p", { class: "small muted" }, "Add the audio of an interview: one button transcribes it (≈ $0.006 per minute), reviews your answers and maps the conversation; you only pick your voice on the way. Read it on the ", h("a", { href: "#/debriefs" }, "Debriefs page"), "."),
      !info.recordings && h("div", { class: "result warn card" }, "Recordings need OPENAI_API_KEY and ffmpeg on the server."),
      info.recordings && h("div", { class: "row" }, stepSelect, recordBtn, h("span", { class: "small muted" }, "or"), fileInput, uploadBtn),
      list.length ? [...list].reverse().map(recording) : h("p", { class: "muted small" }, "No recording yet."));
  }

  draw();
  load();
  return root;
}
