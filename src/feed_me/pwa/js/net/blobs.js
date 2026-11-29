// Images (protocol.md 4.9): fetched with the credential, so shown from an object URL, and kept in the local store once fetched.

/** An object URL for an image, fetching it first if this device only knows it exists; null when it cannot be had (offline, not allowed). */
export async function blobUrl(store, backend, bid) {
  let row = await store.db.get('blobs', bid);
  if (!row || !row.data) {
    if (!backend) return null;
    try {
      const { bytes, mime } = await backend.blobGet(bid);
      row = { bid, mime: mime || (row && row.mime) || 'application/octet-stream', size: bytes.byteLength, data: bytes };
      await store.db.put('blobs', row);
    } catch { return null; }
  }
  return URL.createObjectURL(new Blob([row.data], { type: row.mime }));
}
