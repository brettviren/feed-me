// Per-device preferences.  localStorage may be missing or throw (private window, blocked data), so every access is guarded and
// the page works without it.  Moves to the IndexedDB `meta` store with the storage layer (pwa.md 6).

const PREFIX = 'feed-me.';

export function get(key, fallback = null) {
  try {
    const v = localStorage.getItem(PREFIX + key);
    return v === null ? fallback : JSON.parse(v);
  } catch { return fallback; }
}

export function set(key, value) {
  try { localStorage.setItem(PREFIX + key, JSON.stringify(value)); return true; } catch { return false; }
}
