const { test } = require('node:test');
const assert = require('node:assert/strict');

test('busy actions reject duplicate invocation and restore the control after failure', async () => {
  global.location = { hash: '' };
  global.localStorage = { getItem: () => null };
  const { busyAction, api } = await import('../app/static/ui.js');
  const attributes = new Map();
  const button = {
    disabled: false,
    setAttribute: (key, value) => attributes.set(key, value),
    removeAttribute: key => attributes.delete(key),
  };
  let reject;
  const pending = new Promise((_, no) => { reject = no; });
  const running = busyAction(button, () => pending);
  assert.equal(button.disabled, true);
  assert.equal(attributes.get('aria-busy'), 'true');
  await busyAction(button, () => assert.fail('duplicate submission'));
  reject(new Error('offline'));
  await assert.rejects(running, /offline/);
  assert.equal(button.disabled, false);
  assert.equal(attributes.has('aria-busy'), false);

  // Request cancellation is control flow, not a connection failure toast.
  global.fetch = async () => { throw new DOMException('cancelled', 'AbortError'); };
  await assert.rejects(api('/api/conversations'), { name: 'AbortError' });
});

test('525 retries a read once and never replays writes', async t => {
  global.location = { hash: '' };
  global.localStorage = { getItem: () => null };
  const { api } = await import('../app/static/ui.js');
  const original = global.fetch;
  t.after(() => { global.fetch = original; });
  let calls = 0;
  global.fetch = async () => ++calls === 2 ? Response.json({ models: [] }) : new Response('', { status: 525 });
  assert.deepEqual(await api('/api/codex-settings'), { models: [] });
  assert.equal(calls, 2);
  await assert.rejects(api('/api/health'), { status: 525 });
  assert.equal(calls, 4);
  for (const method of ['PUT', 'POST', 'DELETE']) {
    await assert.rejects(api('/api/example', { method }), { status: 525 });
  }
  assert.equal(calls, 7);
});
