Golden vectors for the canonical form (docs/design/identity.md 5.3).

`canon.json`: each case has the JSON text `input`, the expected canonical string `canonical` and the SHA-256 `vid` of its UTF-8
bytes.  The `canonical` strings were written by hand and hashed with plain `hashlib`, independently of `feed_me.canon`.
Any other implementation (the PWA's JavaScript) must reproduce all of them.
