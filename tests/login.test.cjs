const test = require("node:test");
const assert = require("node:assert/strict");

test("parallel startup shares a trimmed token and only saves it after success", async () => {
  global.location = { hash: "" };
  const saved = [];
  global.localStorage = { getItem: () => "expired", setItem: (_, token) => saved.push(token) };
  let prompts = 0;
  global.prompt = () => [null, "wrong", "  valid  "][prompts++];
  global.fetch = async (_, { headers }) => Response.json({}, {
    status: headers.get("Authorization") === "Bearer valid" ? 200 : 401,
  });
  const { api } = await import("../app/static/ui.js");
  const start = () => Promise.allSettled(["/api/health", "/api/theme", "/api/projects"].map(path => api(path)));
  for (let i = 1; i <= 2; i++) {
    assert.ok((await start()).every(r => r.reason?.status === 401));
    assert.equal(prompts, i);
    assert.deepEqual(saved, []);
  }
  assert.ok((await start()).every(r => r.status === "fulfilled"));
  await api("/api/health");
  assert.equal(prompts, 3);
  assert.deepEqual(saved, ["valid"]);
});
