// Class P records: how they are keyed in the local store.

/** The key a class P record is stored under: its id, or for the three relations their natural key (as the backend's tables use). */
export function recordKey(r) {
  const part = (...fs) => (fs.every(f => typeof r[f] === 'string' && r[f]) ? [r.type, ...fs.map(f => r[f])].join('/') : null);
  if (r.type === 'publication') return part('owner', 'vid');
  if (r.type === 'equiv') return part('scope', 'member');
  if (r.type === 'slug') return part('namespace', 'name');
  return typeof r.id === 'string' && r.id ? r.id : null;
}
