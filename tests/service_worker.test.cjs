const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync, readdirSync } = require('node:fs');
const vm = require('node:vm');
const source = readFileSync(`${__dirname}/../app/static/sw.js`, 'utf8');
const origin = 'https://home.test';

function worker(missing) {
  const handlers = {}, stores = new Map(), requests = [];
  let status = 200, offline = false, skipped = false;
  const fetch = async request => {
    const url = new URL(typeof request === 'string' ? request : request.url, origin);
    requests.push(url.pathname);
    if (!offline && url.pathname === missing) return new Response("", {status:404});
    if (offline) throw new TypeError('offline');
    return new Response('release:' + url.pathname, { status });
  };
  const key = value => new URL(typeof value === 'string' ? value : value.url, origin).href;
  const caches = {
    async open(name) {
      if (!stores.has(name)) {
        const entries = new Map();
        stores.set(name, {
          entries,
          async match(request) { return entries.get(key(request))?.clone(); },
          async put(request, response) { entries.set(key(request), response.clone()); },
          async addAll(requests) {
            const responses = await Promise.all(requests.map(fetch));
            if (responses.some(r => !r.ok)) throw new Error('install failed');
            requests.forEach((request, i) => entries.set(key(request), responses[i]));
          },
        });
      }
      return stores.get(name);
    },
    async keys() { return [...stores.keys()]; },
    async delete(name) { return stores.delete(name); },
  };
  const context = vm.createContext({ URL, Request, Response, Set, caches, fetch,
    self: { location: { origin }, addEventListener: (name, fn) => handlers[name] = fn,
      skipWaiting: async () => { skipped = true; }, clients: { claim: async () => {} } },
  });
  vm.runInContext(source, context);
  async function dispatch(name, path = '/', method = 'GET') {
    const pending = [];
    let response;
    handlers[name]({ request: new Request(new URL(path, origin), { method }),
      waitUntil: promise => pending.push(promise), respondWith: promise => response = promise });
    await Promise.all(pending);
    return response;
  }
  return { dispatch, stores, caches, requests, context, handlers,
    offline: () => { offline = true; }, fail: () => { status = 503; },
    skipped: () => skipped };
}

test('warm shell and versioned/unversioned modules make zero network requests', async () => {
  const app = worker();
  await app.dispatch('install');
  assert.equal(app.skipped(), true);
  app.requests.length = 0;
  app.offline();
  for (const path of ['/', '/?chat=example', '/?no-css=1', '/assets/app.js?v=60', '/assets/ui.js', '/assets/lagoon.webp']) {
    const response = await app.dispatch('fetch', path);
    assert.equal(response.status, 200);
    assert.equal(await response.text(), 'release:' + new URL(path, origin).pathname);
  }
  assert.deepEqual(app.requests, []);
});

test('API, external, unknown and non-GET requests never enter the shell cache', async () => {
  const app = worker();
  for (const [path, method] of [['/api/health', 'GET'], ['/api/chat', 'POST'], ['/sw.js', 'GET'],
    ['/unknown', 'GET'], ['/assets/not-public.json', 'GET'], ['https://other.test/', 'GET'], ['/', 'POST']]) {
    assert.equal(await app.dispatch('fetch', path, method), undefined);
  }
  assert.deepEqual(app.requests, []);
});

test('failed installation leaves the current release intact and never activates', async () => {
  const app = worker();
  const previous = await app.caches.open('casper-memory-v59');
  await previous.put('/', new Response('previous'));
  app.fail();
  await assert.rejects(app.dispatch('install'), /install failed/);
  assert.equal(app.skipped(), false);
  assert.equal(await (await previous.match('/')).text(), 'previous');
});

test('activation clears only old Casper releases; errors are not cached', async () => {
  const app = worker();
  await app.caches.open('casper-memory-v59');
  await app.caches.open('unrelated-app');
  await app.dispatch('install');
  await app.dispatch('activate');
  assert.equal(app.stores.has('casper-memory-v59'), false);
  assert.equal(app.stores.has('unrelated-app'), true);
  const cache = [...app.stores.entries()].find(([name]) => name.startsWith('casper-memory-'))[1];
  cache.entries.delete(origin + '/assets/icon.svg');
  app.fail();
  assert.equal((await app.dispatch('fetch', '/assets/icon.svg')).status, 503);
  assert.equal(await cache.match('/assets/icon.svg'), undefined);
});

test('precache includes every shipped module, stylesheet and public image', () => {
  const app = worker();
  const paths = vm.runInContext('[...paths]', app.context);
  for (const name of readdirSync(`${__dirname}/../app/static`)) {
    if (name === 'sw.js' || name === 'index.html') continue;
    assert.ok(paths.includes('/assets/' + name), 'Missing static dependency: ' + name);
  }
});

test('settings update control uses the shell release and reloads only on request', async t => {
  const html = readFileSync(__dirname + '/../app/static/index.html', 'utf8');
  const release = html.match(/data-release="(v\d+)"/)[1];
  assert.ok(source.includes('casper-memory-' + release + '"'));
  const { initNotifications } = await import('../app/static/notifications.js');
  const handlers = {};
  let ready = false, reloads = 0, checks = 0;
  const button = {
    dataset: { release },
    toggleAttribute: (_, value) => { ready = value; },
    hasAttribute: () => ready,
  };
  const controller = { postMessage() {} };
  const serviceWorker = {
    controller,
    register: async () => ({ update: async () => { checks++; } }),
    getRegistration: async () => null,
    addEventListener: (name, fn) => { handlers[name] = fn; },
  };
  const old = Object.getOwnPropertyDescriptor(global, 'navigator');
  Object.defineProperty(global, 'navigator', { configurable: true, value: { serviceWorker } });
  global.location = { reload: () => { reloads++; } };
  t.after(() => {
    if (old) Object.defineProperty(global, 'navigator', old);
    else delete global.navigator;
    delete global.location;
  });
  initNotifications({ $: id => id === '#releaseStatus' ? button : {}, toast() {} });
  await Promise.resolve();
  const message = version => handlers.message({ source: controller, data: { release: version } });
  message(release);
  await button.onclick();
  assert.equal(checks, 1);
  message('v' + (Number(release.slice(1)) + 1));
  assert.equal(ready, true);
  assert.equal(reloads, 0);
  await button.onclick();
  assert.equal(reloads, 1);
});

test("a missing water module leaves the chat shell installable", async () => {
  const app = worker("/assets/water.js");
  await app.dispatch("install");
  assert.equal(app.skipped(), true);
  app.offline();
  assert.equal((await app.dispatch("fetch", "/assets/app.js")).status, 200);
  assert.equal((await app.dispatch("fetch", "/assets/water.js")).status, 503);
});

test("notification click recovers from a lost window and preserves the target", async () => {
  const { context, handlers } = worker();
  const opened = [], posted = [];
  const client = {url: origin + "/", focus: async () => client, postMessage: data => posted.push(data.chat)};
  Object.assign(context.self.clients, {
    matchAll: async () => [client], openWindow: async url => opened.push(url),
  });
  async function click() {
    let done;
    handlers.notificationclick({notification:{data:{chat:"a b"}, close(){}}, waitUntil:p=>done=p});
    await done;
  }
  await click();
  assert.deepEqual(posted, ["a b"]);
  client.focus = async () => {throw Error("suspended")};
  await click();
  assert.deepEqual(opened, ["/?chat=a%20b"]);
});


test("each shared module resolves to one URL across the shell and lazy panels", () => {
  const dir = __dirname + "/../app/static";
  const modules = new Map();
  for (const file of readdirSync(dir).filter(name => name.endsWith(".js"))) {
    const text = readFileSync(dir + "/" + file, "utf8");
    for (const [, name, query = ""] of text.matchAll(/["']\.\/([\w-]+\.js)(\?[^"']*)?["']/g)) {
      if (modules.has(name)) assert.equal(query, modules.get(name), file + " imports " + name);
      modules.set(name, query);
    }
  }
  assert.ok(modules.has("plugin_panel.js") && modules.has("channel_ui.js"));
});
