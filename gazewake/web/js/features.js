// The analysis tabs (docs/FEATURES_SPEC.md). One entry per feature, in the order the tabs appear.
// Each module exports  mount(host, ctx) -> { resize(), destroy(), onShow?(), onHide?() }  and is loaded the first time its tab is opened.
// An entry may carry  feature: "<name>"  (the name the server module gives to routes.feature()): the tab is shown only when the session JSON lists that
// name in `features` (js/analysis.js), so a server module that did not load leaves no tab behind. A session without a `features` list shows every tab.
// The Gaze tab reads the gaze map, which gazewake/api_metrics.py serves, so it names that module's feature.
export const TABS = [
  { id: "metrics", label: "Metrics", module: "./metrics.js", feature: "metrics" },
  { id: "gaze", label: "Gaze", module: "./gazemap.js", feature: "metrics" },
  { id: "alignment", label: "Alignment", module: "./alignment.js", feature: "alignment" },
  { id: "aoi", label: "Areas", module: "./aoi.js", feature: "aoi" },
  { id: "stats", label: "Statistics", module: "./statistics.js", feature: "stats" },
  { id: "clap", label: "Clap", module: "./clap_sync.js", feature: "clap_sync" },
  { id: "survey", label: "Survey", module: "./survey.js", feature: "survey" },
  { id: "stimulus", label: "Stimulus", module: "./stimulus.js", feature: "stimulus" },      // an optional feature: off unless GAZEWAKE_FEATURES or features.txt names it (gazewake/features.py)
  { id: "live", label: "Live", module: "./live.js", feature: "live" },                      // an optional feature, too: the ninth tab when everything optional is on
  { id: "voice", label: "Voice", module: "./voice.js", feature: "voice" },                  // an optional feature, too (experimental): the tenth tab when everything optional is on
  { id: "face", label: "Face", module: "./face.js", feature: "face" },                      // an optional feature, too (experimental): the eleventh tab when everything optional is on
];
