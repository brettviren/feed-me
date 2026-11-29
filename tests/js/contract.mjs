// What any database adapter must do.  One list of cases, run against memory.js under Node (tests/js/adapter.test.mjs) and against
// the real IndexedDB in headless Chromium (tests/e2e/store.mjs): so the fast tests mean something about the real thing.
//
// `contract(open, assert)` -> [{name, run}] where `open(schema)` gives a fresh adapter.  No imports: the browser run evaluates this
// text as it is.

const SCHEMA = {
  version: 1,
  stores: {
    things: { keyPath: 'id', indexes: { kind: { keyPath: 'kind' }, tags: { keyPath: 'tags', multiEntry: true }, order: { keyPath: ['kind', 'name', 'id'] } } },
    pairs: { keyPath: ['a', 'b'], indexes: {} },
    other: { keyPath: 'id', indexes: {} },
  },
};

export function contract(open, assert) {
  const thing = (id, kind, name, tags = []) => ({ id, kind, name, tags });
  const ids = rows => rows.map(r => r.id);
  const cases = [];
  const test = (name, run) => cases.push({ name, run });

  test('put, get, delete', async () => {
    const db = await open(SCHEMA);
    assert.equal(await db.get('things', 'x'), undefined);
    await db.put('things', thing('x', 'a', 'X'));
    assert.deepEqual(await db.get('things', 'x'), thing('x', 'a', 'X'));
    await db.put('things', thing('x', 'a', 'X2'));
    assert.equal((await db.get('things', 'x')).name, 'X2');
    await db.delete('things', 'x');
    assert.equal(await db.get('things', 'x'), undefined);
  });

  test('getMany reads several keys in one transaction, in order, undefined for a missing one', async () => {
    const db = await open(SCHEMA);
    await db.put('things', thing('a', 'k', 'A')); await db.put('things', thing('c', 'k', 'C'));
    const r = await db.getMany('things', ['c', 'b', 'a']);
    assert.deepEqual([r[0] && r[0].id, r[1], r[2] && r[2].id], ['c', undefined, 'a']);
    assert.deepEqual(await db.getMany('things', []), []);
  });

  test('array keys', async () => {
    const db = await open(SCHEMA);
    await db.put('pairs', { a: 'v1', b: 'own' });
    await db.put('pairs', { a: 'v1', b: 'viewed' });
    assert.deepEqual(await db.get('pairs', ['v1', 'viewed']), { a: 'v1', b: 'viewed' });
    assert.equal(await db.count('pairs'), 2);
  });

  test('scan orders by key and honors range, direction and limit', async () => {
    const db = await open(SCHEMA);
    for (const id of ['d', 'b', 'a', 'c', 'e']) await db.put('things', thing(id, 'k', id));
    assert.deepEqual(ids(await db.scan('things')), ['a', 'b', 'c', 'd', 'e']);
    assert.deepEqual(ids(await db.scan('things', { lower: 'b', upper: 'd' })), ['b', 'c', 'd']);
    assert.deepEqual(ids(await db.scan('things', { lower: 'b', lowerOpen: true, upper: 'd', upperOpen: true })), ['c']);
    assert.deepEqual(ids(await db.scan('things', { dir: 'prev', limit: 2 })), ['e', 'd']);
    assert.equal(await db.count('things', { lower: 'c' }), 3);
  });

  test('an index lists by its key, then by primary key', async () => {
    const db = await open(SCHEMA);
    await db.put('things', thing('2', 'b', 'x'));
    await db.put('things', thing('1', 'b', 'x'));
    await db.put('things', thing('3', 'a', 'x'));
    assert.deepEqual(ids(await db.scan('things', { index: 'kind' })), ['3', '1', '2']);
    assert.equal(await db.count('things', { index: 'kind', lower: 'b', upper: 'b' }), 2);
  });

  test('a multi-entry index has one entry per element', async () => {
    const db = await open(SCHEMA);
    await db.put('things', thing('1', 'a', 'x', ['red', 'hot']));
    await db.put('things', thing('2', 'a', 'x', ['red']));
    await db.put('things', thing('3', 'a', 'x', []));
    assert.deepEqual(ids(await db.scan('things', { index: 'tags', lower: 'red', upper: 'red' })), ['1', '2']);
    assert.equal(await db.count('things', { index: 'tags', lower: 'hot', upper: 'hot' }), 1);
    assert.equal(await db.count('things', { index: 'tags' }), 3);
  });

  test('a compound index pages by prefix: [kind] .. [kind, []] holds every key of that kind, in order', async () => {
    const db = await open(SCHEMA);
    for (const [id, kind, name] of [['1', 'r', 'pie'], ['2', 'r', 'apple'], ['3', 'i', 'zest'], ['4', 'r', 'pie']]) await db.put('things', thing(id, kind, name));
    const r = await db.scan('things', { index: 'order', lower: ['r'], upper: ['r', []] });
    assert.deepEqual(ids(r), ['2', '1', '4']);
    // continue after a key
    const next = await db.scan('things', { index: 'order', lower: ['r', 'pie', '1'], lowerOpen: true, upper: ['r', []] });
    assert.deepEqual(ids(next), ['4']);
  });

  test('a transaction over several stores commits together', async () => {
    const db = await open(SCHEMA);
    await db.tx(['things', 'other'], 'readwrite', async t => {
      await t.put('things', thing('1', 'a', 'x'));
      await t.put('other', { id: 'o' });
      assert.equal((await t.get('things', '1')).id, '1');   // sees its own write
    });
    assert.equal((await db.get('other', 'o')).id, 'o');
  });

  test('a transaction that throws leaves nothing behind', async () => {
    const db = await open(SCHEMA);
    await db.put('things', thing('keep', 'a', 'x'));
    await assert.rejects(db.tx(['things', 'other'], 'readwrite', async t => {
      await t.put('things', thing('lost', 'a', 'x'));
      await t.put('other', { id: 'lost' });
      await t.delete('things', 'keep');
      throw new Error('boom');
    }), /boom/);
    assert.deepEqual(ids(await db.scan('things')), ['keep']);
    assert.equal(await db.count('other'), 0);
  });

  test('clear empties one store only', async () => {
    const db = await open(SCHEMA);
    await db.put('things', thing('1', 'a', 'x')); await db.put('other', { id: 'o' });
    await db.tx(['things'], 'readwrite', t => t.clear('things'));
    assert.equal(await db.count('things'), 0);
    assert.equal(await db.count('other'), 1);
  });

  test('values are copies: changing what was read does not change what is stored', async () => {
    const db = await open(SCHEMA);
    await db.put('things', thing('1', 'a', 'x', ['t']));
    const v = await db.get('things', '1'); v.tags.push('changed');
    assert.deepEqual((await db.get('things', '1')).tags, ['t']);
  });

  return cases;
}
