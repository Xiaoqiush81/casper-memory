const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const {readFileSync} = require("node:fs");

function surface(reduce = false, rain = false) {
  const handlers = {}, frames = new Map(), arcs = [];
  let time = 0, id = 0;
  const listen = (name, fn) => { handlers[name] = fn; };
  const ctx = {clearRect(){}, beginPath(){}, stroke(){}, arc(...args){ arcs.push(args); }};
  const canvas = {remove(){this.removed=true;},getContext: type => type === "2d" ? ctx : null, addEventListener: listen};
  const panel = {
    addEventListener: listen, prepend(){},
    getBoundingClientRect: () => ({width:390,height:844,left:10,top:20}),
  };
  const sandbox = {
    AbortController, panel, rain, textureProgram(){}, wallpaper(){}, Image: class { naturalWidth = 900; },
    document: {createElement: () => canvas, addEventListener: listen,
      documentElement:{dataset:{surfaceStyle:"aero"},hasAttribute:()=>true}},
    ResizeObserver: class {observe(){} disconnect(){}}, MutationObserver: class {observe(){} disconnect(){}},
    matchMedia: () => ({ matches: reduce, addEventListener: listen }),
    performance:{now:()=>time},
    requestAnimationFrame(fn){ frames.set(++id, fn); return id; },
    cancelAnimationFrame(key){frames.delete(key);},
  };
  const src = readFileSync(__dirname+"/../app/static/water.js","utf8");
  const dispose = vm.runInNewContext(src.replace(/^import .*/,"").replace("export function","function")+"\nbindWater(panel, () => true, () => rain)",sandbox);
  return {dispose,frames,canvas,arcs,handlers,
    tap(x,control=false){handlers.pointerdown({target:{closest:()=>control},clientX:x,clientY:120});},
    tick(t){time=t; const pending=[...frames.values()]; frames.clear(); pending.forEach(fn=>fn(t));}};
}

test("chat water shares one frame, bounds wakes, and stops when settled",()=>{
  const w=surface();
  for(let i=0;i<20;i++) w.tap(80+i);
  assert.equal(w.frames.size,1);
  w.tick(400);
  assert.equal(w.arcs.length,18);
  assert.deepEqual(w.arcs[0].slice(0,2),[84,100]);
  assert.equal(w.canvas.hidden,false);
  w.tick(1500);
  assert.equal(w.frames.size,0);
  assert.equal(w.canvas.hidden,true);
});

test("controls and reduced motion stay quiet, visibility cancels pending frames",()=>{
  const reduced=surface(true);
  reduced.tap(40);
  assert.equal(reduced.frames.size,0);
  const w=surface();
  w.tap(40,true);
  assert.equal(w.frames.size,0);
  w.tap(50);
  w.handlers.visibilitychange();
  assert.equal(w.frames.size,0);
});

test("unmount cancels pending water and releases the canvas exactly once",()=>{
  const w=surface();
  w.tap(70);
  w.dispose();
  w.dispose();
  assert.equal(w.frames.size,0);
  assert.equal(w.canvas.removed,true);
});

test("tap rain shares the bounded wake pool and leaves no idle frame",()=>{
  const w=surface(false,true);
  w.tap(100);
  w.tick(860);
  assert.equal(w.arcs.length,12);
  w.arcs.length=0;
  for(let i=0;i<10;i++) w.tap(150+i);
  assert.equal(w.frames.size,1);
  w.tick(1720);
  assert.equal(w.arcs.length,18);
  w.tick(2400);
  assert.equal(w.frames.size,0);
  assert.equal(w.canvas.hidden,true);
});
