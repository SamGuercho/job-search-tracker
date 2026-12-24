// The free hours of the week, painted on a grid: a column per day, a row per hour (or half hour). Drag from a free cell
// to block, from a blocked one to free, over several hours and days at once; a day's or an hour's name does the whole
// column or row. On a touch screen a tap changes one cell, and holding then dragging paints (a plain swipe scrolls).
import { h, mount } from "../ui.js";

const DAYS = [["sun", "Sun", "Sunday"], ["mon", "Mon", "Monday"], ["tue", "Tue", "Tuesday"], ["wed", "Wed", "Wednesday"],
  ["thu", "Thu", "Thursday"], ["fri", "Fri", "Friday"], ["sat", "Sat", "Saturday"]];
const QUARTERS = 96;        // the hours are kept as quarters of an hour, whatever the rows show
const MORNING = 7 * 4;      // the rows before are folded, unless some are free
const HOLD_MS = 250;
const clock = (q) => `${String(Math.floor(q / 4)).padStart(2, "0")}:${String((q % 4) * 15).padStart(2, "0")}`;
const quarter = (hhmm) => Number(hhmm.slice(0, 2)) * 4 + Math.round(Number(hhmm.slice(3)) / 15);

function ranges(day) {
  const out = [];
  for (let q = 0; q < QUARTERS; q++) {
    if (!day[q]) continue;
    const start = q;
    while (q < QUARTERS && day[q]) q++;
    out.push(`${clock(start)}-${clock(q)}`);
  }
  return out;
}

/** `free`: {"mon": ["19:00-22:00"], …}. Gives the element and value(), the same shape with every day. */
export function weekGrid(free = {}) {
  const week = DAYS.map(([id]) => {
    const day = new Array(QUARTERS).fill(false);
    for (const r of free[id] || []) {
      const [a, b] = r.split("-").map(quarter);
      day.fill(true, a, b);
    }
    return day;
  });
  const texts = Object.values(free).flat();
  let step = texts.some((r) => !/^\d\d:00-\d\d:00$/.test(r)) ? 2 : 4;   // quarters per row
  let from = week.some((day) => day.slice(0, MORNING).includes(true)) ? 0 : MORNING;
  let cells = [];   // [row][day]
  let focus = [0, 0];

  const grid = h("div", { class: "week-grid", role: "group", "aria-label": "Free hours of the week" });
  const summary = h("div", { class: "small", "aria-live": "polite" });
  const options = h("div", { class: "row wrap small" });

  const rowStart = (r) => from + r * step;
  const state = (r, d) => {
    const q = week[d].slice(rowStart(r), rowStart(r) + step);
    return q.every(Boolean) ? "on" : q.some(Boolean) ? "part" : "off";
  };
  const set = (r, d, on) => week[d].fill(on, rowStart(r), rowStart(r) + step);

  const refresh = () => {
    cells.forEach((row, r) => row.forEach((el, d) => {
      const s = state(r, d);
      if (el.dataset.s === s) return;
      el.dataset.s = s;
      el.setAttribute("aria-pressed", s === "on" ? "true" : s === "part" ? "mixed" : "false");
      el.title = `${DAYS[d][2]} ${clock(rowStart(r))}–${clock(rowStart(r) + step)}: ${{ on: "free", part: "partly free", off: "never proposed" }[s]}`;
      el.setAttribute("aria-label", el.title);
    }));
    // the days with the same hours together: "Sun, Mon 19:00–22:00"
    const groups = new Map();
    week.forEach((day, d) => {
      const text = ranges(day).join(", ").replaceAll("-", "–");
      if (text) groups.set(text, [...(groups.get(text) || []), DAYS[d][1]]);
    });
    const hours = week.flat().filter(Boolean).length / 4;
    mount(summary, hours
      ? [h("b", {}, `${hours} h free a week`), " · ", [...groups].map(([text, days]) => `${days.join(", ")} ${text}`).join(" · ")]
      : h("span", { style: "color:var(--amber)" }, "No free hour yet: paint when you can study, so sessions can be proposed."));
  };
  const toggleAll = (list) => {   // all free -> blocked, else all free
    const on = !list.every(([r, d]) => state(r, d) === "on");
    list.forEach(([r, d]) => set(r, d, on));
    refresh();
  };

  // ------------------------------------------------------------- painting
  let paint = null;    // {anchor: [r, d], on, before}
  let hold = null;     // a finger down, not painting yet: {timer, at: [r, d], x, y}
  const cellAt = (e) => {
    const el = document.elementFromPoint(e.clientX, e.clientY)?.closest?.(".week-cell");
    return el && grid.contains(el) ? [Number(el.dataset.r), Number(el.dataset.d)] : null;
  };
  const paintTo = ([r, d]) => {
    week.forEach((day, i) => day.splice(0, QUARTERS, ...paint.before[i]));
    const [r0, d0] = paint.anchor;
    for (let i = Math.min(r, r0); i <= Math.max(r, r0); i++) {
      for (let j = Math.min(d, d0); j <= Math.max(d, d0); j++) set(i, j, paint.on);
    }
    refresh();
  };
  const startPaint = (at) => {
    paint = { anchor: at, on: state(...at) !== "on", before: week.map((day) => [...day]) };
    paintTo(at);
  };
  const stop = () => { clearTimeout(hold?.timer); hold = null; paint = null; };
  grid.addEventListener("pointerdown", (e) => {
    const at = cellAt(e);
    if (!at || (e.pointerType === "mouse" && e.button !== 0)) return;
    stop();
    if (e.pointerType !== "touch") {
      grid.setPointerCapture?.(e.pointerId);
      return startPaint(at);
    }
    hold = { at, x: e.clientX, y: e.clientY, timer: setTimeout(() => { hold = null; navigator.vibrate?.(10); startPaint(at); }, HOLD_MS) };
  });
  grid.addEventListener("pointermove", (e) => {
    if (hold && Math.hypot(e.clientX - hold.x, e.clientY - hold.y) > 8) stop();   // a swipe: the page scrolls
    const at = paint && cellAt(e);
    if (at) paintTo(at);
  });
  grid.addEventListener("pointerup", () => { if (hold) startPaint(hold.at); stop(); });   // a tap: one cell
  grid.addEventListener("pointercancel", stop);
  grid.addEventListener("touchmove", (e) => { if (paint) e.preventDefault(); }, { passive: false });   // no scroll while painting
  grid.addEventListener("contextmenu", (e) => { if (e.target.closest(".week-cell")) e.preventDefault(); });

  // ------------------------------------------------------------- keyboard
  grid.addEventListener("click", (e) => {   // Enter or Space, screen readers (the pointer is handled above)
    const el = e.detail === 0 && e.target.closest(".week-cell");
    if (el) toggleAll([[Number(el.dataset.r), Number(el.dataset.d)]]);
  });
  const goTo = (r, d) => {
    if (!cells[r]?.[d]) return;
    cells[focus[0]][focus[1]].tabIndex = -1;
    focus = [r, d];
    cells[r][d].tabIndex = 0;
    cells[r][d].focus();
  };
  grid.addEventListener("keydown", (e) => {
    const move = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (!move || !e.target.closest(".week-cell")) return;
    e.preventDefault();
    goTo(focus[0] + move[0], focus[1] + move[1]);
  });

  // ------------------------------------------------------------- draw
  const draw = () => {
    const rows = Array.from({ length: (QUARTERS - from) / step }, (_, r) => r);
    cells = rows.map((r) => DAYS.map((_, d) => h("button", { type: "button", class: "week-cell", "data-r": String(r), "data-d": String(d), tabindex: "-1" })));
    focus = [0, 0];
    cells[0][0].tabIndex = 0;
    grid.classList.toggle("half", step === 2);
    mount(grid,
      h("span"),
      DAYS.map(([, short, name], d) => h("button", { type: "button", class: "week-head", title: `All of ${name}`, onclick: () => toggleAll(rows.map((r) => [r, d])) }, short)),
      rows.map((r) => [
        rowStart(r) % 4 === 0
          ? h("button", { type: "button", class: "week-hour", title: `${clock(rowStart(r))} every day`,
            onclick: () => toggleAll(rows.filter((x) => Math.floor(rowStart(x) / 4) === rowStart(r) / 4).flatMap((x) => DAYS.map((_, d) => [x, d]))) }, clock(rowStart(r)))
          : h("span"),
        cells[r]]));
    mount(options,
      h("span", { class: "week-key" }, h("i", { class: "week-cell", "data-s": "on" }), "free"),
      h("span", { class: "week-key" }, h("i", { class: "week-cell", "data-s": "off" }), "never proposed"),
      h("span", { class: "spacer" }),
      h("button", { type: "button", class: "link small", onclick: () => { step = step === 4 ? 2 : 4; draw(); } }, step === 4 ? "Half hours" : "Whole hours"),
      h("button", { type: "button", class: "link small", onclick: () => { from = from ? 0 : MORNING; draw(); } }, from ? "Show 00:00–07:00" : "Hide 00:00–07:00"),
      h("button", { type: "button", class: "link small", onclick: () => { week.forEach((day) => day.fill(false)); refresh(); } }, "Clear"));
    refresh();
  };
  draw();

  return {
    el: h("div", { class: "stack-tight" }, options, grid, summary),
    value: () => Object.fromEntries(DAYS.map(([id], d) => [id, ranges(week[d])])),
  };
}
