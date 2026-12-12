const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const source = readFileSync(`${__dirname}/../app/static/attachments.js`, 'utf8');
const previewCode = source.slice(source.indexOf('const previewObserver ='), source.indexOf('$("#attachButton").addEventListener'));

test('preview loads near viewport and releases temporary URL after decoding', async () => {
  let callback, calls = 0;
  const revoked = [];
  const context = {
    IntersectionObserver: class {
      constructor(fn) { callback = fn; }
      observe() {} unobserve() {}
    },
    document: { createElement: () => ({ dataset: {}, isConnected: true }) },
    api: async () => { calls++; return {}; },
    URL: { createObjectURL: () => 'blob:preview', revokeObjectURL: url => revoked.push(url) },
  };
  vm.createContext(context);
  vm.runInContext(previewCode, context);
  const img = context.attachmentPreview({ id: 'file', name: 'photo.jpg' });
  assert.equal(calls, 0);
  callback([{ target: img, isIntersecting: true }]);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(img.src, 'blob:preview');
  img.onload();
  assert.deepEqual(revoked, ['blob:preview']);
  img.isConnected = false;
  img.src = '';
  callback([{ target: img, isIntersecting: true }]);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(img.src, '');
});
