// What a running copy says about itself (pwa.md 15.3).  Pure.

/** "2026-11-29T14:02:11Z" -> "2026-11-29 14:02 UTC"; anything else is shown as it came. */
export function formatBuilt(iso) {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::\d{2})?Z$/.exec(String(iso));
  return m ? `${m[1]} ${m[2]} UTC` : String(iso);
}

/** "feed-me 0.1.0 · build a1b2c3d4e5f6 · built 2026-11-29 14:02 UTC" */
export function label({ version, build, built }) {
  return `feed-me ${version} · build ${build} · built ${formatBuilt(built)}`;
}

/** The form for a banner, which says which build is waiting even when the version has not moved: "0.1.1 · build bbbbbbbbbbbb · built 2026-11-30 09:15 UTC". */
export function short({ version, build, built }) {
  return `${version} · build ${build} · built ${formatBuilt(built)}`;
}
