const { test } = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const vm = require("node:vm");

function element() {
  return {
    style: { setProperty() {} }, children: [], setAttribute() {},
    append(child) { this.children.push(child); child.parentNode = this; },
    prepend(child) { this.children.unshift(child); child.parentNode = this; },
    remove() {
      const siblings = this.parentNode.children;
      siblings.splice(siblings.indexOf(this), 1);
      this.parentNode = null;
    },
    querySelector() { return this.children.find(child => child.className === "section-status"); },
  };
}
const source = readFileSync(__dirname + "/../app/static/panels.js", "utf8");
const { loadSection, panel } = vm.runInNewContext(
  source.replaceAll("export function", "function").replace("export async", "async") + "\n({loadSection, panel})",
  { document: { createElement: element } }
);

test("a slower previous result cannot overwrite a newer panel read", async () => {
  const target = element(), renders = [];
  let finish;
  const old = loadSection(target, "old", () => new Promise(resolve => { finish = resolve; }), value => renders.push(value));
  assert.match(target.children[0].textContent, /old/);
  await loadSection(target, "new", async () => 2, value => renders.push(value));
  finish(1);
  await old;
  assert.deepEqual(renders, [2]);
  assert.equal(target.children.length, 0);
});

test("failed section retries in place without removing the editor", async () => {
  const target = element(), editor = element();
  target.append(editor);
  let attempts = 0;
  await loadSection(target, "test", async () => {
    if (!attempts++) throw Error("offline");
    return "ready";
  }, value => editor.value = value);
  assert.equal(target.children[0].textContent, "offline");
  await target.children[0].children[0].onclick();
  assert.equal(target.children[0], editor);
  assert.equal(editor.value, "ready");
});

test("panel construction does not load hidden tabs and direct entry selects only its own tab", () => {
  const dialog = element(), header = element(), visits = [];
  dialog.querySelector = () => header;
  dialog.querySelectorAll = () => [];
  const select = panel(dialog, ["profiles","budget"], name => visits.push(name));
  dialog.open = true;
  select("budget");
  assert.deepEqual(visits, ["budget"]);
});

test("tool switches stay expanded after saving and respect local limits", async () => {
  const source = readFileSync(__dirname + "/../app/static/plugin_panel.js", "utf8");
  const nodes = new Map();
  function createElement(tag) {
    return {
      tag, children: [], setAttribute() {}, addEventListener() {}, setCustomValidity() {},
      append(...items) { this.children.push(...items); },
      replaceChildren(...items) { this.children = items; },
      querySelector() { return this.children.find(item => item.tag === "details" && item.open); },
      querySelectorAll() {
        return this.children.flatMap(item => item.tag === "input" ? [item] : item.querySelectorAll());
      },
      showModal() { this.open = true; },
      focus() { this.focused = true; },
    };
  }
  function $(id) {
    if (!nodes.has(id)) nodes.set(id, createElement(id));
    return nodes.get(id);
  }
  $("#activityForm").elements = new Proxy({}, { get: (_, key) => $(key) });
  const data = {
    activity: { rules: { start: 8, end: 22 } },
    plugins: [{ id: "time", enabled: true, available: true }],
    tools: [{ id: "images", enabled: true, available: true }, { id: "space", enabled: false, available: false }],
  };
  const api = async (path, request) => {
    if (request) {
      assert.equal(path, "/api/plugins/images");
      assert.equal(request.method, "PUT");
      data.tools[0].enabled = JSON.parse(request.body).enabled;
    }
    return data;
  };
  vm.runInNewContext(source.replace(/^import .*$/gm, "").replaceAll("export function", "function")
    + "\ninitPluginPanel({})", { $, api, panel: () => () => {}, document: { createElement } });
  await $("#openPlugins").onclick();
  const options = $("#pluginOptions");
  assert.equal(options.children.length, 5, $("#pluginFeedback").textContent);
  assert.equal(options.children.filter(c => c.tag === "label").length, 3);
  const [image, space] = options.querySelectorAll("input");
  assert.equal(space.disabled, true);
  image.checked = false;
  await image.onchange();
  assert.equal(data.tools[0].enabled, false);
  assert.equal(options.children.some(c => c.tag === "details"), false);
  assert.equal(options.querySelectorAll("input")[0].focused, true);
  assert.equal(data.plugins[0].enabled, true);
});

const channelSource = readFileSync(__dirname + "/../app/static/log_console.js", "utf8");

test("QQ timings separate model and tool work, and keep older records readable", () => {
  const timings = vm.runInNewContext(channelSource.slice(channelSource.indexOf("const seconds ="),
    channelSource.indexOf("function record(")) + "\ntimings");
  const lines = timings({ model: 100, selected: 200, dispatch: 500, receipt: 2000,
    generated: 3000, saved: 3100, sent: 3200 });
  assert.ok(lines.includes("执行工具 1.50 秒"));
  assert.ok(lines.includes("组织回复 1.00 秒"));
  assert.ok(lines.includes("全部发送 0.10 秒"));
  assert.deepEqual([...timings({ model: 150, generated: 450 })], ["生成回复 0.30 秒"]);
});

test("leaving the QQ console ignores a late result even if the request resolves", async () => {
  let finish;
  const api = () => new Promise(resolve => { finish = resolve; });
  const { events, stopConsole } = vm.runInNewContext(
    "let activeRead, jobsRead, timer;" +
    channelSource.slice(channelSource.indexOf("async function events("), channelSource.indexOf("export function startConsole")).replace("export ", "") +
    "\n({events,stopConsole})",
    { api, jobs() {}, clearTimeout, $:()=>({dataset:{}}), AbortController, URLSearchParams, FormData: class extends Map {},
      filters: [], base: "", feedback: assert.fail, list: { replaceChildren: assert.fail } }
  );
  const read = events();
  stopConsole();
  finish({ items: [] });
  await read;
});
