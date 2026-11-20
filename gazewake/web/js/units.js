// Plain names for the units of the signals, used by every part that shows a unit (side panel, signal tracks, map).
// The server sends the unit as written in the database ("degC"); people should read the usual sign ("°C").

export const UNITS = Object.freeze({ degC: "°C" });

/** The unit as people write it: "degC" -> "°C"; any other unit is shown as it is; "" when there is none. */
export function unitLabel(unit) {
  if (!unit) return "";
  const u = String(unit);
  return Object.prototype.hasOwnProperty.call(UNITS, u) ? UNITS[u] : u;
}
