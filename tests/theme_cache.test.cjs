const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');
const source = readFileSync(`${__dirname}/../app/static/theme.js`, 'utf8');
const cacheCode = source.slice(source.indexOf('  const themeCache ='), source.indexOf('  async function loadTheme()'));

test('saved appearance paints before network; recovery does not overwrite the saved CSS preference', () => {
  const document = {name: 'Lagoon', tokens: {surface_style: 'lagoon'}, css_enabled: true, custom_css: 'body{}'};
  const rendered = [], writes = [];
  const context = vm.createContext({ recovery: true, saved: null,
    localStorage: { getItem: () => JSON.stringify(document), setItem: (_, value) => writes.push(JSON.parse(value)) },
    applyThemeDocument: value => rendered.push(value),
  });
  vm.runInContext(cacheCode, context);
  assert.equal(rendered.length, 1);
  assert.equal(rendered[0].css_enabled, false);
  assert.equal(writes.length, 0);
  context.acceptTheme(document);
  assert.equal(writes[0].css_enabled, true);
  assert.equal(document.css_enabled, true);
  assert.equal(rendered[1].css_enabled, false);
});

test('corrupt or denied storage cannot prevent a server theme from applying', () => {
  for (const raw of ['invalid json', null, '{}']) {
    const rendered = [];
    const context = vm.createContext({ recovery: false, saved: null,
      localStorage: { getItem: () => raw, setItem: () => { throw new Error('quota'); } },
      applyThemeDocument: value => rendered.push(value),
    });
    vm.runInContext(cacheCode, context);
    assert.equal(rendered.length, 0);
    context.acceptTheme({name:'Fresh',tokens:{}});
    assert.equal(rendered[0].name, 'Fresh');
  }
});
