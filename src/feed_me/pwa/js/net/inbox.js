// The Inbox: what other people and my other devices ask of me, and what happened (pwa.md 7.3, protocol.md 5.3, 5.6, 5.7).  Approvals and offers are asked
// of the backend when the page opens (they are only ever decided online); notices are the log the sync engine keeps in `meta`.

/** What is waiting on me, from the backend: devices and people asking in, and grants offered to me. */
export async function loadWaiting(backend) {
  const [a, g] = await Promise.all([backend.call('approval-list', {}), backend.call('grant-list', { direction: 'offered' })]);
  return { approvals: a.approvals, offers: g.grants };
}

export const decide = (backend, id, approve) => backend.call('approval-decide', { id, approve }, { request: true });
export const acceptOffer = (backend, id) => backend.call('grant-accept', { id }, { request: true });
export const declineOffer = (backend, id) => backend.call('grant-decline', { id }, { request: true });

/** The notices kept on this device, newest first. */
export async function storedNotices(store) { return [...(await store.meta('notices', []))].reverse(); }

/** Mark everything up to the newest notice read, here and on the backend. */
export async function markRead(backend, store) {
  const all = await store.meta('notices', []);
  if (!all.length) return;
  const upTo = all[all.length - 1].n;
  await backend.call('notices-read', { up_to: upTo }, { request: true });
  await store.db.put('meta', { key: 'notices', value: all.map(n => ({ ...n, read: n.read || new Date().toISOString() })) });
}

/** One sentence for a notice, or null for the ones that are only bookkeeping. */
export function describeNotice(n) {
  const d = n.data || {};
  switch (n.kind) {
    case 'grant-offered': return { text: `${d.by_handle || 'Someone'} offered you something to accept.`, to: 'offers' };
    case 'grant-accepted': return { text: `${d.by_handle || 'Someone'} accepted what you shared.` };
    case 'grant-revoked': return { text: 'A share to you was taken back.  What you kept stays.' };
    case 'grant-failed': return { text: `A share could not be made: ${d.why || 'unknown reason'}.` };
    case 'device-added': return { text: `A new device (${d.label || 'device'}) was added to your account.` };
    case 'device-approved': return { text: `${d.label || 'A device'} was approved.` };
    case 'device-denied': return { text: `${d.label || 'A device'} was refused.` };
    case 'device-revoked': return { text: `${d.label || 'A device'} was removed from your account.` };
    case 'approval-needed': return { text: d.about === 'device' ? `A device (${d.label || 'device'}) is waiting for your approval.` : d.about === 'step_up' ? 'One of your devices asks you to confirm an action.' : `${d.handle || 'Someone'} is asking to join (${d.about}).`, to: 'approvals', check: d.check };
    case 'contact-formed': return { text: 'A contact was made.' };
    case 'member-added': return { text: `Someone joined a kitchen as ${d.role}.` };
    case 'access-ended': return { text: `Your access to a kitchen ended (${d.why}).` };
    case 'invite-minted': return { text: 'An invitation was made.' };
    case 'invite-cancelled': return { text: 'An invitation was cancelled.' };
    case 'request-denied': return { text: 'A request was turned down.' };
    case 'request-done': return { text: 'A request finished.' };
    case 'account-removed': return { text: 'An account was removed.' };
    case 'recovery-code-made': return { text: 'A recovery code was made.' };
    case 'recovery-used': return { text: 'A recovery code was used.' };
    default: return { text: n.kind.replace(/-/g, ' ') };
  }
}
