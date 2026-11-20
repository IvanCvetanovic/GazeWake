// The Areas tab as the self-test opens it in the real analysis drawer: the drawer calls mount(host, ctx) with two arguments, so the options of the self-test (a fake
// overlay, quick timers) travel in window.__aoiOptions. Nothing else is different from js/aoi.js.
import { mount as realMount } from "../js/aoi.js";

export function mount(host, ctx) {
  const handle = realMount(host, ctx, window.__aoiOptions || {});
  window.__aoiHandle = handle;                    // (the driver and the cases reach the model and the overlay through it)
  return handle;
}
