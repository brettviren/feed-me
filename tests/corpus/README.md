Frozen regression corpora, one directory per schema generation (docs/design/evolution.md section 11).

`gN/*.jsonl` hold real objects (versions with real IDs, drafts, class P records, a blob) as written by generation N's code.
**Never edit or regenerate these files.**  `tests/test_corpus.py` requires that every line is still accepted, every version's
ID still equals the hash of its stored bytes, every object upcasts to a valid object of the current generation, and the store
returns each object unchanged.  If a change makes the corpus fail, the change is wrong.

`g1/world.jsonl` was written from the example world of `tests/world.py` when generation 1 was current (commit following
2e3657a).
