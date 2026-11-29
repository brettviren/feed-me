// Where the device keeps what links it to a backend: the base URLs, the backend's ID, and the credential.  A small database of its own, apart
// from the library (pwa.md 6, id-auth.md 5.5): clearing or migrating the library never touches the credential, and the credential is never exported.
// One link for now; the store is keyed so several can come later.

import { openIdb } from '../store/idb.js';

export const AUTH_SCHEMA = { version: 1, stores: { links: { keyPath: 'id', indexes: {} } } };
const KEY = 'current';

/** `open(schema)` is the adapter's opener (default: IndexedDB `feed-me-auth`). */
export async function openCredentials({ open = schema => openIdb('feed-me-auth', schema) } = {}) {
  const db = await open(AUTH_SCHEMA);
  return {
    db,
    async get() { return (await db.get('links', KEY)) || null; },
    async save(link) { await db.put('links', { ...link, id: KEY }); return link; },
    async patch(p) { const cur = await db.get('links', KEY); if (cur) await db.put('links', { ...cur, ...p, id: KEY }); },
    async clear() { await db.delete('links', KEY); },
  };
}
