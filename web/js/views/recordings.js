// Interview recordings card (application page): upload → estimate → transcribe → pick your voice → debrief.
// Nothing is spent before "Transcribe"; each step shows its estimated cost, then what it actually cost.
import { call, fileUrl, upload } from "../api.js";
import { attempt, confirmSheet, h, markdown, mount, share, svg, toast, usd } from "../ui.js";

const LANGUAGES = [["", "Same as the interview"], ["English", "English"], ["Hebrew", "Hebrew · עברית"], ["French", "French"]];
const STATUS = {
  uploaded: "Ready to transcribe", transcribing: "Transcribing…", choose_speaker: "Which voice is yours?",
  analyzing: "Writing the debrief…", done: "Debrief ready", error: "Failed",
};

const LEVEL = { strong: "Strong", mixed: "Mixed", weak: "Weak" };
const level = (score) => (score >= 7 ? "strong" : score >= 5 ? "mixed" : "weak");
const scorePill = (score) => h("span", { class: `score ${score >= 7 ? "good" : "low"}` }, `${score}/10`);
const clock = (s) => `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

export function recordingsCard(company, info) {
  const root = h("div", { class: "card recordings" });
  let list = [];
  let busy = false;
  const here = location.hash;

  const load = async () => {
    list = await call("recording.list", { company: company.id }).catch(() => list);
    draw();
    if (list.some((r) => r.status === "transcribing" || r.status === "analyzing")) {
      setTimeout(() => { if (location.hash === here) load(); }, 8000);  // stops when you leave the page
    }
  };

  const minutes = (s) => (s >= 60 ? `${Math.round(s / 60)} min` : `${Math.round(s)} s`);
  const total = (o) => Object.values(o || {}).reduce((a, b) => a + (b || 0), 0);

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
        toast("Uploaded: check the estimate, then transcribe");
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
        toast("Recording saved: check the estimate, then transcribe");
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

  const languageSelect = (value = "") => h("select", { title: "Language of the debrief" },
    LANGUAGES.map(([v, label]) => h("option", { value: v, selected: v === value }, label)));

  const costLine = (r) => {
    const est = r.estimate_usd || {};
    const spent = r.cost_usd || {};
    const parts = [`Estimate: transcription ${usd(est.transcription)} + debrief ${usd(est.analysis)}`];
    if (Object.keys(spent).length) parts.push(`spent so far: ${usd(total(spent))}`);
    return h("div", { class: "small muted" }, parts.join(" · "));
  };

  const uploaded = (r) => {
    const lang = languageSelect(r.language);
    return [costLine(r), h("div", { class: "row" }, lang,
      h("button", { class: "primary", onclick: () => act(() => call("recording.transcribe", { id: r.id, language: lang.value }), "Transcription started") },
        `Transcribe · ≈ ${usd(total(r.estimate_usd))}`))];
  };

  const chooseSpeaker = (r) => [
    h("p", { class: "small" }, "The transcription found these voices. Which one is you? (Our guess is highlighted.)"),
    r.speakers.map((s) => h("div", { class: `speaker ${s.speaker === r.me ? "guess" : ""}` },
      h("div", { class: "row" }, h("b", {}, `Voice ${s.speaker}`), h("span", { class: "small muted" }, ` · ${s.words} words`), h("span", { class: "spacer" }),
        h("button", { class: s.speaker === r.me ? "primary" : "", onclick: () => act(() => call("recording.choose_speaker", { id: r.id, me: s.speaker }), "Writing the debrief") },
          `This is me · ≈ ${usd(r.estimate_usd?.analysis)}`)),
      s.samples.map((t) => h("div", { class: "small muted sample", dir: "auto" }, `“${t}”`)))),
    costLine(r)];

  // The strength of each stretch of the interview over time: one bar per stretch, as wide as it lasted.
  const strengthGraph = (r) => {
    const narrow = window.innerWidth < 700;
    const W = narrow ? 360 : 760, H = 170, L = 22, R = 6, T = 8, B = 20;
    const last = r.timeline[r.timeline.length - 1].end;
    const x = (s) => L + (s / last) * (W - L - R);
    const y = (v) => T + (1 - v / 10) * (H - T - B);
    const tip = h("div", { class: "chart-tip", role: "tooltip", hidden: true });
    const show = (e, t) => {
      tip.replaceChildren(h("b", {}, `${t.score}/10 ${LEVEL[level(t.score)]}`), ` · ${t.title}`,
        h("div", { class: "muted" }, `${clock(t.start)} to ${clock(t.end)}`), h("div", { dir: "auto" }, t.why));
      tip.hidden = false;
      const box = e.currentTarget.getBoundingClientRect();
      tip.style.left = `${Math.max(140, Math.min(box.left + box.width / 2, document.documentElement.clientWidth - 140))}px`;
      tip.style.top = `${box.top + y(t.score) * (box.height / (H - T - B)) - 14}px`;
    };
    const hide = () => { tip.hidden = true; };
    const step = [60, 120, 300, 600, 900, 1200, 1800, 3600].find((s) => last / s <= (narrow ? 5 : 9)) || 7200;
    const ticks = Array.from({ length: Math.floor(last / step) + 1 }, (_, i) => i * step);
    return h("div", { class: "strength" },
      h("div", { class: "row small muted legend" }, Object.entries(LEVEL).map(([k, label]) =>
        h("span", {}, h("i", { class: `key ${k}` }), `${label} (${{ strong: "7 to 10", mixed: "5 to 6", weak: "0 to 4" }[k]})`))),
      svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "strength-chart", role: "group", "aria-label": "Strength over the interview, 0 to 10" },
        [0, 5, 10].map((v) => [svg("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "grid" }),
          svg("text", { x: L - 6, y: y(v) + 4, class: "axis", "text-anchor": "end" }, String(v))]),
        ticks.map((s) => svg("text", { x: x(s), y: H - 4, class: "axis", "text-anchor": !s ? "start" : x(s) > W - 30 ? "end" : "middle" }, clock(s))),
        r.timeline.map((t) => {
          const left = x(t.start), width = Math.max(x(t.end) - left - 2, 1.5);
          const height = Math.max(y(0) - y(t.score), 3);
          return svg("g", { class: "pt", tabindex: 0, role: "img", "aria-label": `${clock(t.start)}, ${t.title}: ${t.score} out of 10. ${t.why}`,
            onpointerenter: (e) => show(e, t), onpointerleave: hide, onfocus: (e) => show(e, t), onblur: hide },
          svg("rect", { x: left, y: T, width: width + 2, height: H - T - B, class: "hit" }),
          svg("rect", { x: left, y: y(0) - height, width, height, rx: Math.min(3, width / 2), class: `fill ${level(t.score)}` }));
        })),
      tip,
      h("details", {}, h("summary", {}, `Stretch by stretch (${r.timeline.length})`),
        r.timeline.map((t) => h("div", { class: "debrief-q" },
          h("div", { class: "row" }, scorePill(t.score), h("span", { class: "time" }, clock(t.start)), h("b", { dir: "auto" }, t.title)),
          h("p", { class: "small", dir: "auto" }, t.why)))));
  };

  const moments = (d, kind, title) => {
    const list = (d.moments || []).filter((m) => m.kind === kind);
    return list.length > 0 && h("details", { open: true }, h("summary", {}, `${title} (${list.length})`),
      list.map((m) => h("div", { class: "debrief-q" },
        h("div", { class: "row" }, h("span", { class: "time" }, m.at), h("b", { dir: "auto" }, m.what)),
        h("p", { class: "small", dir: "auto" }, m.why),
        m.say_instead && h("p", { class: "small", dir: "auto" }, h("i", {}, "Say instead: "), m.say_instead))));
  };

  const points = (label, list) => list?.length > 0
    && [h("p", { class: "md-h" }, label), h("ul", { class: "small" }, list.map((m) => h("li", { dir: "auto" }, m)))];

  const debrief = (r) => {
    const d = r.debrief;
    const avg = d.questions.length ? (d.questions.reduce((a, q) => a + q.score, 0) / d.questions.length).toFixed(1) : null;
    const lang = languageSelect(r.language);
    const transcript = h("details", {
      ontoggle: async (e) => {
        if (!e.target.open || e.target.dataset.loaded) return;
        e.target.dataset.loaded = "1";
        const t = await call("recording.transcript", { id: r.id });
        e.target.append(h("pre", { class: "transcript", dir: "auto" }, t.text));
      },
    }, h("summary", {}, "Full transcript"));
    return h("div", { class: "stack-tight" },
      h("div", { class: "small muted" }, `Cost: ${usd(total(r.cost_usd))} (transcription ${usd(r.cost_usd?.transcription)}, debrief ${usd(r.cost_usd?.analysis)}) · estimate was ${usd(total(r.estimate_usd))}`,
        r.debrief_file && [" · ", h("a", { href: fileUrl(r.debrief_file), target: "_blank" }, "📄 Debrief")], " · ",
        h("a", { href: "#", onclick: (e) => { e.preventDefault(); share({ title: `Debrief – ${company.name}`, text: debriefText(r) }); } }, "Share")),
      d.overall_score != null && h("div", { class: "row overall" },
        h("span", { class: "cap-now" }, `${d.overall_score}/10`), h("span", { class: "small", dir: "auto" }, d.score_reason)),
      h("div", { class: "md" }, markdown(d.summary)),
      r.timeline?.length > 0 && [h("p", { class: "md-h" }, "When you were strong, when you were weak"), strengthGraph(r)],
      d.overall_score == null && h("p", { class: "small muted" }, "Written before scores and the strength graph existed: tap Redo below to add them."),
      d.next_steps && h("p", { dir: "auto" }, h("b", {}, "Next steps: "), d.next_steps),
      moments(d, "right", "What went right"),
      moments(d, "wrong", "What went wrong"),
      h("details", { open: true }, h("summary", {}, `Questions (${d.questions.length})${avg ? ` · average ${avg}/10` : ""}`),
        d.questions.map((q) => h("div", { class: "debrief-q" },
          h("div", { class: "row" }, scorePill(q.score), q.at && h("span", { class: "time" }, q.at), h("b", { dir: "auto" }, q.question)),
          h("div", { class: "small muted" }, `${q.kind} · ${q.capability} · ${q.topic}`),
          h("p", { class: "small", dir: "auto" }, h("i", {}, "You: "), q.answer_summary),
          h("p", { class: "small", dir: "auto" }, q.feedback),
          points("Went well", q.went_well), points("Went wrong", q.went_wrong), points("Missed", q.missed)))),
      h("details", {}, h("summary", {}, "Strengths and what to improve"),
        h("p", { class: "md-h" }, "Strengths"), h("ul", {}, d.strengths.map((s) => h("li", { dir: "auto" }, s))),
        h("p", { class: "md-h" }, "To improve"), h("ul", {}, d.to_improve.map((s) => h("li", { dir: "auto" }, s)))),
      d.to_revise?.length > 0 && h("details", { open: true }, h("summary", {}, `To revise (${d.to_revise.length})`),
        h("ul", {}, d.to_revise.map((t) => h("li", { dir: "auto" }, h("b", {}, t.topic), h("div", { class: "small muted" }, t.why), h("div", { class: "small" }, t.how))))),
      d.pathos && h("details", { open: true }, h("summary", {}, `Pathos: how you came across · ${d.pathos.score}/10`),
        h("p", { dir: "auto" }, d.pathos.impression),
        r.delivery && h("p", { class: "small muted" }, `You spoke ${Math.round(r.delivery.talk_share * 100)}% of the time, at ${r.delivery.words_per_minute} words per minute. Longest answer: ${clock(r.delivery.longest_answer_s)}.`),
        points("Moments", d.pathos.moments), points("To connect better", d.pathos.suggestions),
        h("p", { class: "small muted" }, "Judged from your words: the transcript doesn't carry the tone of your voice.")),
      h("details", {}, h("summary", {}, "About the role (what they said)"), h("div", { class: "md" }, markdown(d.about_the_role))),
      h("details", {}, h("summary", {}, "Thank-you email"),
        h("pre", { class: "transcript", dir: "auto" }, d.thank_you_email),
        h("button", { onclick: () => share({ title: `Thank you – ${company.name}`, text: d.thank_you_email }) }, "Share or copy")),
      transcript,
      h("div", { class: "row small" }, "Debrief again in ", lang,
        h("button", { onclick: () => act(() => call("recording.reanalyze", { id: r.id, language: lang.value }), "Writing the debrief") }, `Redo · ≈ ${usd(r.estimate_usd?.analysis)}`)));
  };

  const recording = (r) => h("div", { class: "recording" }, header(r),
    r.status === "uploaded" && uploaded(r),
    (r.status === "transcribing" || r.status === "analyzing") && [h("p", { class: "small" }, r.status === "analyzing" ? "⏳ This takes a minute or two. You can leave this page."
      : `⏳ ${r.parts_total ? `${r.parts_done} of ${r.parts_total} parts transcribed. ` : ""}Expect about 4 minutes for a short interview, 10 to 15 for a long one. You can leave this page.`), costLine(r)],
    r.status === "choose_speaker" && chooseSpeaker(r),
    r.status === "error" && [h("div", { class: "result warn card" }, r.error),
      !r.model && r.parts_done > 0 && h("p", { class: "small muted" }, `${r.parts_done} of ${r.parts_total} parts are already transcribed and saved: Retry only does the rest.`),
      h("button", { onclick: () => act(() => call(r.model ? "recording.reanalyze" : "recording.transcribe", { id: r.id, language: r.language }), "Retrying") }, "Retry")],
    r.status === "done" && r.debrief && debrief(r));

  function draw() {
    mount(root,
      h("div", { class: "row" }, h("h2", { style: "margin:0" }, "Interview recordings")),
      h("p", { class: "small muted" }, "Upload the audio of an interview: it is transcribed (≈ $0.006 per minute), you pick your voice, and you get a debrief: an overall score, when you were strong or weak, what went right and wrong, your answers graded, what to revise, how you came across, and a thank-you email. The graded answers go to your Practice page, and the next prep builds on them."),
      !info.recordings && h("div", { class: "result warn card" }, "Recordings need OPENAI_API_KEY and ffmpeg on the server."),
      info.recordings && h("div", { class: "row" }, stepSelect, recordBtn, h("span", { class: "small muted" }, "or"), fileInput, uploadBtn),
      list.length ? [...list].reverse().map(recording) : h("p", { class: "muted small" }, "No recording yet."));
  }

  draw();
  load();
  return root;
}

// Plain-text debrief for the share sheet (WhatsApp, mail, notes…)
function debriefText(r) {
  const d = r.debrief;
  return [`${r.step_name || "Interview"} · ${r.uploaded_at.slice(0, 10)}`,
    d.overall_score != null && `Overall: ${d.overall_score}/10. ${d.score_reason}`, "", d.summary, "",
    d.next_steps && `Next steps: ${d.next_steps}`, "", "Questions:",
    ...d.questions.map((q) => `- ${q.question} (${q.score}/10): ${q.feedback}`), "",
    "To improve:", ...d.to_improve.map((t) => `- ${t}`)].filter((x) => x !== false && x !== undefined).join("\n");
}
