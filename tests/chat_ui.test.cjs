const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const source = readFileSync(`${__dirname}/../app/static/chat.js`, 'utf8');
// Exercise the actual async event handler without needing a browser or DOM library.
const handler = source.slice(source.indexOf('async function sendMessage('), source.indexOf('function resizeInput('));

for (const fails of [false, true]) {
  test(`a late ${fails ? 'error' : 'reply'} stays out of another conversation`, async () => {
    let resolve, reject, sent, preview;
    const pending = new Promise((yes, no) => { resolve = yes; reject = no; });
    const messages = [];
    const context = {
      state: { currentId: 'original', attachments: [] },
      elements: { input: { value: 'hello', focus() {} }, send: {}, attach: {}, model: {} },
      api: async (path, options) => { preview = options.onDelta; sent = JSON.parse(options.body); return pending; },
      addMessage: (...args) => messages.push(args),
      renderAttachments() {}, resizeInput() {}, toast() {}, loadConversations: async () => {}, refreshHealth: async () => {},
    };
    vm.createContext(context);
    vm.runInContext(handler, context);
    const running = context.sendMessage({ preventDefault() {} });
    context.state.currentId = 'other';
    preview('late text');
    if (fails) reject(new Error('network failed'));
    else resolve({ message: { content: 'reply' }, memories: [], model: 'test', provider: 'test' });
    await running;
    assert.equal(sent.conversation_id, 'original');
    assert.deepEqual(messages.map(row => row[0]), ['user']);
    assert.equal(context.elements.send.disabled, false);
  });
}
