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
