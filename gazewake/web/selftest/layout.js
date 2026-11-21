// What the viewer's layout looks like in THIS window, as numbers, and whether it meets the targets for small laptops (a 1366 x 768 screen at 125 % is a
// 1093 x 614 window): the map view at least 120 px high, nothing clipped or overlapping, no scroll bar on the page, the annotation lane whole, a compact
// playback bar. Used by selftest/e2e.js (the window it runs in) and by tools/selftest_shell.py (a table over window sizes, the window being set over the
// DevTools protocol). The numbers are sizes only: nothing here reads a recording.

export const TARGETS = Object.freeze({
  mapViewMin: 120,          // px, wherever the window is at least mapViewFrom high
  mapViewFrom: 614,         // px
  tracksMin: 288,           // px: the signal panel (axis, one signal, every lane and the annotation lane) is never smaller
  transportMax: 80,         // px: two lines (controls, then readouts and the scrub bar); one line of controls from singleRowFrom
  transportFrom: 640,       // px: below this bar width the bar may need a third line
  singleRowFrom: 1000,      // px of main-column width: the controls and the readouts are one line
  drawerTabsMax: 11,        // the analysis drawer is built for up to this many tabs (selftest/drawer_tabs.html opens it with all of them): the seven that are always there and the four of the optional features (Stimulus, Live, Voice, Face)
  tabLinesMax: 3,           // the tabs wrap onto at most this many lines inside the drawer
  drawerBodyMin: 240,       // px: the open tool keeps at least this much height below the tabs (in a window of mapViewFrom px or more)
});

const rect = (sel) => {
  const e = document.querySelector(sel);
  if (!e) return null;
  const r = e.getBoundingClientRect();
  return { top: r.top, bottom: r.bottom, left: r.left, right: r.right, width: r.width, height: r.height };
};
const round = (n) => Math.round(n * 10) / 10;

/** Sizes and positions (CSS pixels) of what the targets are about. `appOnly`: judge the scroll bar by the app container, not the whole document (a self-test page carries harness elements of its own). */
export function measureLayout({ appOnly = false } = {}) {
  const app = document.querySelector("#app");
  const doc = appOnly ? app : document.documentElement;
  const hint = document.querySelector(".gw-hint");
  const row = document.querySelector(".tp-row");
  const label = document.querySelector(".gw-map-foot label span");
  const lines = {};
  for (const [name, sel] of [["group", ".tp-group"], ["speed", ".tp-speed"], ["sound", ".tp-sound"], ["readout", ".tp-readout"], ["scrub", ".scrub"]]) {
    const r = rect(sel);
    lines[name] = r ? r.top : null;
  }
  const buttons = [...document.querySelectorAll(".gw-lane-ann button")].filter((b) => !b.hidden).map((b) => { const r = b.getBoundingClientRect(); return { bottom: r.bottom, right: r.right, left: r.left, height: r.height }; });
  const ann = rect(".gw-lane-ann"), head = rect(".gw-ann-head");
  const open = app.dataset.analysis === "open";
  const tabEls = open ? [...document.querySelectorAll("#analysis .an-tab")] : [];
  const drawer = open ? rect("#analysis") : null;
  const tabBoxes = tabEls.map((t) => t.getBoundingClientRect());
  const drawerTabs = open && drawer ? {
    count: tabEls.length,
    lines: new Set(tabBoxes.map((r) => Math.round(r.top))).size,                       // the tabs wrap: one top edge per line
    strip: (rect("#analysis .an-tabs") || { height: 0 }).height,
    body: (rect("#analysis .an-body") || { height: 0 }).height,
    outside: tabBoxes.filter((r) => r.left < drawer.left - 0.5 || r.right > drawer.right + 0.5 || r.bottom > drawer.bottom + 0.5).length,
    cut: tabEls.filter((t) => t.scrollWidth > t.clientWidth + 1).length,               // a label wider than its button
  } : null;
  return {
    window: { w: window.innerWidth, h: window.innerHeight, dpr: window.devicePixelRatio },
    pageMinH: parseFloat(getComputedStyle(app).minHeight) || 0,
    scroll: { w: doc.scrollWidth, h: doc.scrollHeight },
    drawer: open ? "open" : "closed",
    tab: open ? ((document.querySelector('.an-tab[aria-selected="true"]') || {}).id || "").replace("an-tab-", "") : "",
    sideCollapsed: (document.querySelector("#sidebar") || {}).dataset ? document.querySelector("#sidebar").dataset.collapsed === "true" : false,
    mapView: rect(".gw-map-view"), mapPanel: rect("#panel-map"), mapBar: rect(".gw-map-bar"), mapFoot: rect(".gw-map-foot"), mapFootLabel: rect(".gw-map-foot label"),
    privacyOverflow: label ? label.scrollWidth - label.clientWidth : 0,
    legendShown: !!document.querySelector(".gw-legend") && getComputedStyle(document.querySelector(".gw-legend")).display !== "none",
    video: rect("#panel-video"), tracks: rect("#panel-tracks"), ann, annHead: head, annButtons: buttons,
    transport: rect("#transport"), status: rect("#statusline"), sidebar: rect("#sidebar"), topbar: rect("#topbar"), analysis: drawer, drawerTabs, main: rect(".main"),
    barRowOverflow: row ? row.scrollWidth - row.clientWidth : 0, lines,
    hint: hint && hint.offsetParent !== null ? { overflow: hint.scrollWidth - hint.clientWidth } : null,
  };
}

const overlaps = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;

/** The targets, one row each: {id, name, ok, got, need}. `ok` is true for a target that does not apply to this window (`need` says so). */
export function judgeLayout(m) {
  const T = TARGETS;
  const rows = [];
  const add = (id, name, ok, got, need) => rows.push({ id, name, ok: !!ok, got, need });
  const w = m.window.w, h = m.window.h;
  const lowWindow = h < m.pageMinH;                                      // below the page minimum the PAGE scrolls (by design)

  const mv = m.mapView ? round(m.mapView.height) : 0;
  const mapApplies = h >= T.mapViewFrom && !!m.mapView;                 // (a recording without a route shows a message instead of the map)
  add("map-view", "the map view is at least " + T.mapViewMin + " px high", !mapApplies || mv >= T.mapViewMin, `${mv} px`, mapApplies ? `>= ${T.mapViewMin} px` : `not required (window under ${T.mapViewFrom} px, or no map)`);

  add("no-scroll", "the page does not scroll", lowWindow || (m.scroll.h <= h + 1 && m.scroll.w <= w + 1), `${m.scroll.w}x${m.scroll.h} in ${w}x${h}`, lowWindow ? `may scroll below ${m.pageMinH} px` : "no scroll bar");

  const names = [["the side panel", m.sidebar], ["the top bar", m.topbar], ["the video", m.video], ["the map", m.mapPanel], ["the signals", m.tracks], ["the playback bar", m.transport], ["the status line", m.status]];
  if (m.analysis) names.push(["the analysis panel", m.analysis]);
  const bad = [];
  for (const [n, r] of names) if (r && !(r.left >= -0.5 && r.right <= w + 0.5 && (lowWindow || (r.top >= -0.5 && r.bottom <= h + 0.5)))) bad.push(`${n} outside the window`);
  for (let i = 0; i < names.length; i++) for (let j = i + 1; j < names.length; j++) if (names[i][1] && names[j][1] && overlaps(names[i][1], names[j][1])) bad.push(`${names[i][0]} overlaps ${names[j][0]}`);
  add("no-overlap", "nothing sticks out or overlaps", !bad.length, bad.length ? bad.slice(0, 3).join("; ") : "clean", "no overlap");

  const tk = m.tracks, ann = m.ann;
  const annBad = [];
  if (!ann) annBad.push("no annotation lane");
  else {
    if (ann.top < tk.top - 0.5 || ann.bottom > tk.bottom + 0.5) annBad.push(`the lane ${Math.round(ann.top)}..${Math.round(ann.bottom)} is cut by its panel ${Math.round(tk.top)}..${Math.round(tk.bottom)}`);
    if (!lowWindow && ann.bottom > h + 0.5) annBad.push("the lane is below the window");
    for (const b of m.annButtons) if (b.bottom > tk.bottom + 0.5 || b.right > m.annHead.right + 0.5 || b.left < m.annHead.left - 0.5 || b.height < 23.5) annBad.push("a button is cut off or too small");
  }
  add("annotation-lane", "the annotation lane is whole", !annBad.length, annBad.length ? annBad[0] : `${Math.round(ann.top)}..${Math.round(ann.bottom)} in ${Math.round(tk.top)}..${Math.round(tk.bottom)}`, "inside its panel and the window");

  add("signal-panel", "the signal panel keeps its minimum height", lowWindow || tk.height >= T.tracksMin - 0.5, `${round(tk.height)} px`, `>= ${T.tracksMin} px`);

  const tr = m.transport, barWide = tr.width >= T.transportFrom;
  add("bar-height", "the playback bar is compact", !barWide || tr.height <= T.transportMax, `${round(tr.height)} px`, barWide ? `<= ${T.transportMax} px` : `not required below ${T.transportFrom} px of bar width`);

  const tops = [m.lines.group, m.lines.speed, m.lines.sound].filter((x) => x !== null);
  const oneLine = !tops.length || Math.max(...tops) - Math.min(...tops) <= 6;
  add("controls-line", "the play, speed and sound controls are one line", !barWide || oneLine, tops.map((t) => Math.round(t)).join("/"), "one line");

  const withControls = m.lines.readout === null || Math.abs(m.lines.readout - m.lines.group) <= 8;
  add("single-row", "from about " + T.singleRowFrom + " px of width the readouts join the controls", tr.width < T.singleRowFrom || withControls, `${Math.round(tr.width)} px wide, readouts ${withControls ? "on" : "below"} the controls`, tr.width >= T.singleRowFrom ? "one line" : `not required below ${T.singleRowFrom} px`);

  add("bar-whole", "nothing in the playback bar is cut off", m.barRowOverflow <= 1, `${m.barRowOverflow} px`, "0 px");

  const mapBad = [];
  if (m.mapBar && m.mapFoot) {
    const p = m.mapPanel;
    for (const [n, r] of [["the map toolbar", m.mapBar], ["the map footer", m.mapFoot], ["the label of Show map background", m.mapFootLabel]]) {
      if (r && (r.bottom > p.bottom + 0.5 || r.top < p.top - 0.5 || r.right > p.right + 0.5 || r.left < p.left - 0.5)) mapBad.push(`${n} is cut off`);
    }
    if (m.privacyOverflow > 1) mapBad.push("the privacy sentence is wider than its box");
    if (m.hint && m.hint.overflow > 1) mapBad.push("the hint of the signal panel is cut off");
  }
  add("map-bars", "the map toolbar, its footer and the hint are whole", !mapBad.length, mapBad.length ? mapBad[0] : "whole", "whole");

  const dt = m.drawerTabs;                                                           // the analysis drawer, when it is open (up to drawerTabsMax tabs)
  const tabBad = [];
  if (dt) {
    if (dt.count > T.drawerTabsMax) tabBad.push(`${dt.count} tabs, the drawer is built for ${T.drawerTabsMax}`);
    if (dt.lines > T.tabLinesMax) tabBad.push(`the tabs need ${dt.lines} lines (at most ${T.tabLinesMax})`);
    if (dt.outside) tabBad.push(`${dt.outside} tab(s) stick out of the drawer`);
    if (dt.cut) tabBad.push(`${dt.cut} tab label(s) are cut off`);
  }
  add("drawer-tabs", "the tabs of the analysis drawer fit (up to " + T.drawerTabsMax + ", on at most " + T.tabLinesMax + " lines)", !dt || !tabBad.length, dt ? (tabBad.length ? tabBad[0] : `${dt.count} tabs on ${dt.lines} line(s)`) : "drawer closed", dt ? "inside the drawer" : "not required while the drawer is closed");
  const bodyApplies = !!dt && h >= T.mapViewFrom;
  add("drawer-body", "the open tool keeps room below the tabs", !bodyApplies || dt.body >= T.drawerBodyMin, dt ? `${round(dt.body)} px` : "drawer closed", bodyApplies ? `>= ${T.drawerBodyMin} px` : "not required (drawer closed, or window under " + T.mapViewFrom + " px)");
  return rows;
}

/** One line for a table: the numbers a person wants to see. */
export function summary(m) {
  const n = (r) => (r ? Math.round(r.height) : "-");
  return { mapView: n(m.mapView), mapPanel: n(m.mapPanel), tracks: n(m.tracks), transport: n(m.transport), video: n(m.video), main: m.main ? Math.round(m.main.width) : 0, legend: m.legendShown, side: m.sideCollapsed ? "folded" : "open" };
}
