const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const source = readFileSync(`${__dirname}/../app/static/chat.js`, 'utf8');
// Exercise the actual async event handler without needing a browser or DOM library.
const handler = source.slice(source.indexOf('async function sendMessage('), source.indexOf('function resizeInput('));
const queueSource = readFileSync(`${__dirname}/../app/static/frame_queue.js`, 'utf8').replace('export function', 'function');

for (const fails of [false, true]) {
 for (const queued of [false, true]) {
  test(`a late ${fails ? 'error' : 'reply'} stays out of another conversation (queued: ${queued})`, async () => {
    let resolve, reject, sent, preview;
    const pending = new Promise((yes, no) => { resolve = yes; reject = no; });
    const messages = [], notices = [];
    const frames = new Map();
    const synced = [];
    const statuses = [];
    const context = {
      showStatus: value => statuses.push(value),
      mic: {getAttribute() {return "false"}}, next: {}, queued: null, resetNext() {},
      pageRequest: 1, syncMessages: async id => synced.push(id),
      state: { currentId: 'original', attachments: [] },
      elements: { input: { value: 'hello', focus() {} }, send: {}, attach: {}, model: {} },
      api: async (path, options) => { preview = options.onDelta; sent = JSON.parse(options.body); return pending; },
      addMessage: (...args) => messages.push(args),
      renderAttachments() {}, resizeInput() {}, toast(text) { notices.push(text); }, loadConversations: async () => {}, refreshHealth: async () => {},
      requestAnimationFrame(fn) { frames.set(1, fn); return 1; },
      cancelAnimationFrame(id) { frames.delete(id); },
    };
    vm.createContext(context);
    vm.runInContext(queueSource + '\n' + handler, context);
    const running = context.sendMessage({ preventDefault() {} });
    preview("", "recording");
    assert.deepEqual(statuses, ["正在输入…", "正在录音…"]);
    if (queued) preview('queued while original was active');
    context.pageRequest += 2;
    context.state.currentId = queued ? 'original' : 'other';
    preview('late text');
    if (!queued) assert.equal(frames.size, 0);
    for (const callback of frames.values()) callback();
    frames.clear();
    if (fails) reject(new Error('network failed'));
    else resolve({ message: { content: 'reply' }, memories: [], model: 'test', provider: 'test' });
    await running;
    assert.equal(statuses.at(-1), "");
    assert.deepEqual(notices, []);
    assert.deepEqual(synced, [context.state.currentId]);
    assert.equal(sent.conversation_id, 'original');
    assert.deepEqual(messages.map(row => row[0]), ['user']);
    assert.equal(context.elements.send.disabled, false);
  });
 }
}

test('growing the composer follows the last message only when pinned', () => {
  const resize = source.slice(source.indexOf('function resizeInput('), source.indexOf('$("#composer").addEventListener'));
  for (const start of [600, 150]) {
    const input = { style: {}, scrollHeight: 164 };
    const messages = {
      scrollHeight: 1200,
      get clientHeight() { return input.style.height ? 480 : 600; },
      get scrollTop() { return this.top; },
      set scrollTop(value) { this.top = Math.min(value, this.scrollHeight - this.clientHeight); },
      top: start,
    };
    vm.runInNewContext(resize + 'resizeInput()', { elements: { input, messages } });
    assert.equal(messages.scrollTop, start === 600 ? 720 : start);
  }
});
