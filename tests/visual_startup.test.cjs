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
      loadBilling:noop, loadProjects:noop, refreshHealth:noop, loadConversations:noop, toast:noop,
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
