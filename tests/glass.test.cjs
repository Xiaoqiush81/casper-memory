const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const {readFileSync} = require("node:fs");

test("touch glass snapshots fixed controls, skips continuous scroll, and releases resources", () => {
  const events = new EventTarget(), frames = new Map();
  const touch = Object.assign(new EventTarget(), {matches:true});
  const rect = {left:0,top:0,width:44,height:44,bottom:44};
  let dialog = null, canvas, draws = 0, releases = 0, selector;
  const pane = {
    matches: () => !dialog, getBoundingClientRect: () => rect, querySelector: () => canvas,
    append: node => {canvas = node;},
  };
  const chat = {
    getBoundingClientRect: () => ({...rect,width:390,height:844}),
    querySelectorAll: query => {selector = query; return [pane];},
  };
  const document = Object.assign(events, {
    documentElement: {...chat,dataset:{surfaceStyle:"aero"},hasAttribute:()=>true},
    querySelector: q => q === "dialog[open]" ? dialog : q === ".chat-panel" ? chat : null,
    querySelectorAll: q => q === ".lens" && canvas ? [canvas] : [],
    createElement: () => ({
      remove(){ canvas = null; },
      getContext(){ return {canvas:this,clearRect(){},drawImage(){draws++;}}; },
    }),
  });
  const gl = {
    canvas:new EventTarget(), getUniformLocation(){}, texImage2D(){}, viewport(){},
    uniform1i(_,value){assert.equal(value,dialog ? 0 : 1);}, uniform2f(){}, uniform3f(){}, uniform1f(){}, drawArrays(){},
    getExtension: () => ({loseContext(){releases++;}}),
  };
  class Observer {observe(){} disconnect(){}}
  const source = readFileSync(__dirname+"/../app/static/glass.js","utf8");
  const dispose = vm.runInNewContext(source.replace(/^import .*/,"").replace("export function","function")+"\ninitGlass()",{
    document, window:Object.assign(new EventTarget(),{devicePixelRatio:3}), innerHeight:844,
    getComputedStyle:()=>({borderTopLeftRadius:"50%"}), AbortController,
    matchMedia:q=>q.includes("pointer") ? touch : {matches:false},
    textureProgram:()=>({gl}), wallpaper:()=> "photo",
    ResizeObserver:Observer, MutationObserver:Observer,
    Image: class {complete=true;naturalWidth=1024;set src(value){this.onload();}removeAttribute(){}},
    requestAnimationFrame(fn){frames.set(1,fn);return 1;}, cancelAnimationFrame(id){frames.delete(id);},
  });
  const tick = () => {const fn=frames.get(1);frames.clear();fn();};
  tick();
  assert.match(selector,/composer-box/);
  assert.doesNotMatch(selector,/provider-card/);
  assert.equal(canvas.width,88);
  document.closest = () => true;
  document.dispatchEvent(new Event("scroll"));
  assert.equal(frames.size,0);
  document.dispatchEvent(new Event("scrollend"));
  tick();
  assert.equal(draws,1);
  dialog = chat;
  canvas = null;
  document.dispatchEvent(new Event("scrollend"));
  tick();
  assert.match(selector,/choice-field/);
  assert.match(selector,/panel-tabs/);
  assert.match(selector,/theme-actions/);
  assert.match(selector,/pluginOptions/);
  assert.doesNotMatch(selector,/memory-card|conversation-item/);
  assert.equal(draws,2);
  touch.matches=false;
  touch.dispatchEvent(new Event("change"));
  document.dispatchEvent(new Event("scroll"));
  tick();
  assert.equal(draws,2);
  dispose();
  dispose();
  assert.equal(canvas,null);
  assert.equal(releases,1);
});
