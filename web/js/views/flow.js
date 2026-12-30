// The map of an interview: its subjects over time, each branch stemming from the subject that brought it up, coloured
// by the debrief's score. Wide screens: time runs left to right. Phones: the same tree, top to bottom, indented.
import { h, svg } from "../ui.js";

const BOX = 172, HEIGHT = 52, ROW = 72, GAP = 26, STEM = 18;  // px

/** Where each subject goes: x from its start time, one lane per branch. Branches never cross: a subject's whole
 *  branch is laid out before the next one gets a lane, and everything in it starts right of the subject's stem. */
export function layout(topics, last, width) {
  const kids = new Map(topics.map((t) => [t.number, []]));
  for (const t of topics) if (t.came_from !== null) kids.get(t.came_from).push(t);
  const scale = Math.max(width - BOX, 1) / Math.max(last, 1);
  const placed = new Map();
  const ends = [];  // per lane, the right edge of what is already there
  for (const root of topics.filter((t) => t.came_from === null)) {
    const spots = [];
    let lanes = 1;
    const put = (t, lane, from) => {
      const x = Math.max(t.starts[0] * scale, from);
      spots.push({ t, lane, x });
      const children = kids.get(t.number);
      // the first follow-up that fits beside its parent goes on along the same line, the others branch off below
      const straight = children.find((c) => c.starts[0] * scale >= x + BOX + GAP);
      if (straight) put(straight, lane, 0);
      for (const c of children) if (c !== straight) put(c, lanes++, x + STEM + GAP);
    };
    put(root, 0, 0);
    const left = Math.min(...spots.map((s) => s.x));
    let top = 0;  // the highest place where this branch overlaps nothing
    while (Array.from({ length: lanes }, (_, i) => ends[top + i] ?? -Infinity).some((end) => end + GAP > left)) top++;
    for (const s of spots) {
      placed.set(s.t.number, { x: s.x, y: (top + s.lane) * ROW });
    }
    for (let i = 0; i < lanes; i++) ends[top + i] = Math.max(ends[top + i] ?? -Infinity, ...spots.filter((s) => s.lane === i).map((s) => s.x + BOX));
  }
  return { placed, scale, width: Math.max(width, ...[...placed.values()].map((p) => p.x + BOX)), height: ends.length * ROW };
}

/** `level(score)` gives the colour class, `clock(s)` the time; `onpick(topic)` fills `detail`, the element that
 *  describes the chosen subject: under the map, or on phones right under the subject. */
export function flowMap(topics, last, { level, clock, onpick, detail }) {
  const phone = window.innerWidth < 760;
  let chosen = null;
  const parent = new Map(topics.map((t) => [t.number, t.came_from]));
  const buttons = new Map();
  const edges = new Map();
  const box = (t, style = "") => {
    const b = h("button", { class: `flow-node ${t.score === null ? "none" : level(t.score)}`, style, "data-topic": t.number, title: t.title, onclick: () => {
      if (phone && chosen === t) {  // a second tap closes it
        chosen = null;
        b.classList.remove("on");
        b.setAttribute("aria-pressed", "false");
        return detail.remove();
      }
      pick(t);
      if (phone) b.after(detail);
      detail.scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    },
      "aria-label": `${t.title}, ${clock(t.starts[0])}, ${t.score === null ? "no score" : `${t.score} out of 10`}` },
    h("span", { class: "flow-title", dir: "auto" }, t.title),
    h("span", { class: "flow-meta" }, h("b", {}, t.score === null ? "–" : `${t.score}/10`), h("span", {}, clock(t.starts[0])),
      t.starts.length > 1 && h("span", { title: `Came back at ${t.starts.slice(1).map(clock).join(", ")}` }, `↩ ${t.starts.length - 1}`)));
    buttons.set(t.number, b);
    return b;
  };
  // Choosing a subject lights the path that led to it, back to where it began
  const pick = (t) => {
    chosen = t;
    const path = new Set();
    for (let n = t.number; n !== null && n !== undefined; n = parent.get(n)) path.add(n);
    buttons.forEach((b, n) => { b.classList.toggle("on", n === t.number); b.setAttribute("aria-pressed", String(n === t.number)); });
    edges.forEach((e, n) => e.classList.toggle("on", path.has(n)));
    onpick(t);
  };

  let el;
  if (phone) {
    const branch = (n) => {
      const list = topics.filter((t) => t.came_from === n);
      return list.length > 0 && h("ul", {}, list.map((t) => {
        const li = h("li", { class: `flow-item ${t.brought_by === "candidate" ? "yours" : ""}` }, box(t), branch(t.number));
        edges.set(t.number, li);
        return li;
      }));
    };
    el = h("div", { class: "flow-tree" }, branch(null));
  } else {
    el = h("div", { class: "flow-scroll" });
    const draw = () => {
      const { placed, scale, width, height } = layout(topics, last, Math.max(el.clientWidth - 20, 700));
      const step = [60, 120, 300, 600, 900, 1200, 1800, 3600].find((s) => last / s <= 9) || 7200;
      const lines = topics.filter((t) => t.came_from !== null).map((t) => {
        const a = placed.get(t.came_from), b = placed.get(t.number), mid = b.y + HEIGHT / 2;
        const e = svg("path", { class: `flow-edge ${t.brought_by === "candidate" ? "yours" : ""}`,
          d: a.y === b.y ? `M${a.x + BOX},${mid} H${b.x}` : `M${a.x + STEM},${a.y + HEIGHT} V${mid - 10} Q${a.x + STEM},${mid} ${a.x + STEM + 10},${mid} H${b.x}` });
        edges.set(t.number, e);
        return e;
      });
      el.replaceChildren(h("div", { class: "flow-canvas", style: `width:${width}px; height:${height + 22}px` },
        svg("svg", { width, height: height + 22, "aria-hidden": "true" },
          Array.from({ length: Math.floor(last / step) + 1 }, (_, i) => i * step).map((s) => [
            svg("line", { class: "flow-tick", x1: s * scale + 0.5, x2: s * scale + 0.5, y1: 0, y2: height }),
            svg("text", { class: "flow-axis", x: s * scale + 4, y: height + 14 }, clock(s))]),
          lines),
        topics.map((t) => box(t, `left:${placed.get(t.number).x}px; top:${placed.get(t.number).y}px; width:${BOX}px; height:${HEIGHT}px`))));
    };
    requestAnimationFrame(() => { if (el.isConnected) { draw(); pick(topics[0]); } });  // its width is known once it is on the page
  }
  return el;
}
