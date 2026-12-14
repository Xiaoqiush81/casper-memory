const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const source = readFileSync(`${__dirname}/../app/static/library.js`, 'utf8');
const handlers = source.slice(source.indexOf('  function invalidate('), source.indexOf('  function refresh('));

test('superseded search cannot overwrite results or clear the current loading state', async () => {
  const pending = [];
  const attributes = new Map();
  let replacements = 0;
  const list = {
    setAttribute: (key, value) => attributes.set(key, value),
    removeAttribute: key => attributes.delete(key),
    replaceChildren: () => replacements++, querySelector: () => null, append() {},
  };
  const context = {
    AbortController, URLSearchParams, state: {}, chats: list,
    document: { createElement: () => ({}) },
    api: (_, options) => new Promise(resolve => pending.push({ resolve, signal: options.signal })),
  };
  vm.createContext(context);
  vm.runInContext(handlers, context);
  const first = context.load(list, null, 'old');
  const second = context.load(list, null, 'new');
  assert.equal(pending[0].signal.aborted, true);
  pending[0].resolve([]); // A server may finish even after client cancellation.
  await first;
  assert.equal(replacements, 0);
  assert.equal(attributes.get('aria-busy'), 'true');
  pending[1].resolve([]);
  await second;
  assert.equal(replacements, 1);
  assert.equal(attributes.has('aria-busy'), false);

  const third = context.load(list, null, 'leaving page');
  context.invalidate(list);
  pending[2].resolve([]);
  await third;
  assert.equal(replacements, 1);
});
