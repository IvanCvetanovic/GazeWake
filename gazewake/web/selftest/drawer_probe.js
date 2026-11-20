// A tab module for the self-tests of the analysis drawer: it only records what the drawer does to it.
window.__probe = window.__probe || [];
export function mount(host, ctx) {
  window.__probe.push("mount");
  host.textContent = "probe tab";
  return {
    resize() { window.__probe.push("resize"); },
    onShow() { window.__probe.push("show"); },
    onHide() { window.__probe.push("hide"); },
    destroy() { window.__probe.push("destroy"); },
  };
}
