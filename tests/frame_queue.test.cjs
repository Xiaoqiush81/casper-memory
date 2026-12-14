const { test } = require('node:test');
const assert = require('node:assert/strict');

test('stream chunks are ordered, batched, and cancelled on completion', async () => {
  const { frameQueue } = await import('../app/static/frame_queue.js');
  const frames = new Map();
  let id = 0;
  global.requestAnimationFrame = fn => { frames.set(++id, fn); return id; };
  global.cancelAnimationFrame = id => frames.delete(id);
  const writes = [];
  const queue = frameQueue(text => writes.push(text));
  for (let i = 0; i < 100; i++) queue.push(String(i) + ',');
  assert.equal(frames.size, 1);
  assert.equal(writes.length, 0);
  const callback = [...frames.values()][0];
  frames.clear();
  callback();
  assert.equal(writes[0], Array.from({length: 100}, (_, i) => i + ',').join(''));
  queue.push('stale');
  queue.cancel();
  assert.equal(frames.size, 0);
  assert.equal(writes.length, 1);
  queue.push('fresh');
  [...frames.values()][0]();
  assert.equal(writes[1], 'fresh');
});
