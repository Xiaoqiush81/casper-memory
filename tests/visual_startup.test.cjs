const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const {readFileSync} = require("node:fs");
const source = readFileSync(__dirname + "/../app/static/app.js","utf8");
for (const slow of [false,true]) {
  test("notification opens independently of " + (slow ? "pending" : "failed") + " theme",async () => {
    const opened = [];
    const noop = async () => {};
    vm.runInNewContext(source.slice(source.indexOf("const linkedChat =")), {
      location:{search:"?chat=demo",pathname:"/"}, URLSearchParams, history:{replaceState:noop},
      loadBilling:noop, loadProjects:()=>Promise.reject(Error("projects offline")), refreshHealth:()=>new Promise(()=>{}), loadConversations:noop, toast:noop,
      loadTheme:()=>slow ? new Promise(()=>{}) : Promise.reject(Error("offline")),
      openNotificationChat:id=>opened.push(id),
    });
    await new Promise(setImmediate);
    assert.deepEqual(opened,["demo"]);
  });
}

test("late visual imports cannot resurrect a disabled effect", async () => {
  const { optionalEffect } = await import("../app/static/effects.js");
  let resolve, mounts = 0, removals = 0;
  const toggle = optionalEffect(() => new Promise(done => { resolve = done; }));
  const mount = () => { mounts++; return () => removals++; };
  const pending = toggle(true);
  await toggle(false);
  resolve(mount);
  await pending;
  assert.equal(mounts, 0);
  for (let i = 0; i < 20; i++) {
    const ready = toggle(true);
    resolve(mount);
    await ready;
    await toggle(true);
    await toggle(false);
    await toggle(false);
  }
  assert.deepEqual([mounts, removals], [20, 20]);
});

test("a push refreshes a busy chat, preserves the link on failure and ignores late clicks", async () => {
  let fail = true, resolveOld;
  const selected = [], retry = {}, urls = [];
  const context = {
    URL, location: {href:"https://home.test/?chat=same&no-css=1"},
    state: {currentId:"same"}, elements: {send:{disabled:true}},
    document: {querySelectorAll:()=>[]}, $:()=>retry, toast(){},
    history: {replaceState:(_,__,url)=>urls.push(url.search)},
    api: async path => {
      if (path.endsWith("/old")) return new Promise(done=>resolveOld=done);
      if (path.endsWith("/messages")) {
        if (fail) throw Error("offline");
        return [{id:"delivered"}];
      }
      return {id:path.split("/").pop()};
    },
    selectConversation: async (chat, page) => selected.push([chat.id, page[0].id]),
  };
  vm.runInNewContext(source.slice(source.indexOf("async function openNotificationChat"),source.indexOf("enhanceChoices(document)")),context);
  await context.openNotificationChat("same");
  assert.equal(retry.hidden,false);
  assert.deepEqual(urls,[]);
  assert.deepEqual(selected,[]);
  fail = false;
  await retry.onclick();
  assert.deepEqual(urls,["?no-css=1"]);
  const old = context.openNotificationChat("old");
  await context.openNotificationChat("latest");
  resolveOld({id:"old"});
  await old;
  assert.deepEqual(selected,[["same","delivered"],["latest","delivered"]]);
});
