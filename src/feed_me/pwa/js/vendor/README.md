# Vendored code

| File | Source | Version | SHA-256 |
|---|---|---|---|
| `lit-html.js` | https://cdn.jsdelivr.net/npm/lit-html@3.2.1/lit-html.js (the published, minified ES module; no imports) | 3.2.1 | `52315c7ed64b9c8d467dfcb4e55e5ec98d15c43b7c6149382118b74ea311b9d6` |
| `json-schema.js` | https://cdn.jsdelivr.net/npm/@cfworker/json-schema@4.1.1/+esm (the bundled, minified ES module; no imports; no `eval`) | 4.1.1 | `acee4b52a50d7e1b16b692205f7172606261da9ca77e2384ebb53c7815f6fc30` |

License of `lit-html.js`: BSD-3-Clause (`lit-html.LICENSE`).  `json-schema.js` is MIT licensed (`json-schema.LICENSE`).  It validates drafts and finalized bodies against the backend's own schema documents (served under `schema/`); the documents' `$dynamicRef` is written out per mode by `core/validate.js` because this library does not follow dynamic references (the answers equal Python's on 1,800 vectors).  Do not edit; replace by fetching a pinned version and updating this table.
