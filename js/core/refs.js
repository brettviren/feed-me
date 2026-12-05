// Where a body refers to other things (feed_me/refs.py): dependencies must resolve and are pinned at finalize.  DOM-free.
export const VID = /^sha256:[0-9a-f]{64}$/;
export const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** Every dependency reference slot in `body`: [{container, key, role}].  `role` is the entity type the reference must point at (`graph` for a dish's `of`). */
export function refSlots(body) {
  const out = [];
  for (const f of body.foods || []) if ('ingredient' in f) out.push({ container: f, key: 'ingredient', role: 'ingredient' });
  for (const s of body.steps || []) for (const a of s.equipment || []) out.push({ container: a, key: 'equipment', role: 'equipment' });
  for (const m of body.members || []) out.push({ container: m, key: 'recipe', role: 'recipe' });
  if ('of' in body) out.push({ container: body, key: 'of', role: 'graph' });
  return out;
}

/** A copy of `body` with each dependency reference replaced by `fn(role, ref)`. */
export function mapRefs(body, fn) {
  const out = structuredClone(body);
  for (const { container, key, role } of refSlots(out)) container[key] = fn(role, container[key]);
  return out;
}
