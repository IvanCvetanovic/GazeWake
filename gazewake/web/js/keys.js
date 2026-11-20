// Keyboard shortcuts that work on every keyboard layout.
//
// `ev.key` is the character the layout produces: on a Russian or Greek layout the key in the place of "A" produces a Cyrillic or Greek letter, so a
// shortcut written as `key === "a"` never fires. `ev.code` names the physical key ("KeyA") whatever the layout. The rule: a Latin letter is taken as it
// is (this keeps German, French AZERTY, Dvorak ... right, because the person sees that letter on the key); only when the layout produces a letter outside
// Latin do we use the physical key's place. Typing in text fields is not affected: callers check for text fields before they look at shortcuts.

/**
 * The shortcut name of a key press: a lower-case Latin letter for letter keys ("a", "g", "z"), else `ev.key` unchanged ("1", "Delete", "ArrowLeft", " ").
 * A press made while an input method is composing, or a dead key, is never mapped to a letter.
 */
export function shortcutKey(ev) {
  const key = typeof ev.key === "string" ? ev.key : "";
  if (/^[A-Za-z]$/.test(key)) return key.toLowerCase();
  if (ev.isComposing || !/^[^\x00-\x7f]$/u.test(key) || typeof ev.code !== "string") return key;
  const m = /^Key([A-Z])$/.exec(ev.code);
  return m ? m[1].toLowerCase() : key;
}
