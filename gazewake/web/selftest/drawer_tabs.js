// The viewer with an analysis drawer that holds as many tabs as it is built for (selftest/layout.js: TARGETS.drawerTabsMax = 11), to look at how they lie
// in a small window. The tabs are stand-ins with the labels of the planned tools; each opens selftest/drawer_probe.js, which only says "probe tab".
// The page of the viewer (index.html) is fetched and built here, like selftest/shell.js does; #app gets data-state="ready" when the viewer is up.
import { start } from "../js/main.js";
import * as api from "../js/api.js";
import { mount as mountAnalysis } from "../js/analysis.js";

const PROBE = "../selftest/drawer_probe.js";
export const ALL_TABS = ["Metrics", "Gaze", "Alignment", "Areas", "Statistics", "Clap", "Survey", "Stimulus", "Live", "Voice", "Face"].map((label) => ({ id: label.toLowerCase(), label, module: PROBE }));

const html = await (await fetch(api.base)).text();
const doc = new DOMParser().parseFromString(html, "text/html");
for (const n of [...doc.body.children].filter((e) => e.tagName !== "SCRIPT" && e.tagName !== "NOSCRIPT").reverse()) document.body.prepend(document.importNode(n, true));
api.prefs.remove("analysis");
api.prefs.remove("sidebar");
window.__probe = [];
window.__app = await start({ search: "", panels: { analysis: (host, ctx) => mountAnalysis(host, ctx, { tabs: ALL_TABS }) } });
