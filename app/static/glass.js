import { textureProgram, wallpaper } from "./texture.js?v=81";
// Snapshot bounded controls only. History, project and memory rows stay CSS-only.
const chatControls = ".composer-box, .topbar .plain, #manualMode";
const panelControls = [
  ".dialog-head :is(.plain,.icon-button)", ".panel-tabs",
  ":is(#settingsSheet,#chatSheet) .sheet-items > :is(button,label)",
  ".choice-field:not(#chatSheet *)", ".primary", ".theme-actions > :is(label,button)",
  "#pluginOptions > label", ".billing-card .ghost", "#cancelMemoryEdit", "#pushTest", "#removeMessage",
  ":is(.provider-actions,.personality-actions,.css-toolbar,.provider-card-config) > :is(button,label.file-button)",
].join(",");
const drawerControls = ".drawer-head button, .drawer-row, .drawer-foot button";
const libraryControls = ".library-head button, .chat-search, .drawer-row";
const touch = matchMedia("(pointer: coarse)");
const root = document.documentElement;
const fragment = `
precision highp float;
uniform sampler2D photo;
uniform vec2 size;
uniform vec3 scene;
uniform float radius;
uniform float density;
uniform bool dock;
void main() {
  vec2 xy = vec2(gl_FragCoord.x, size.y - gl_FragCoord.y);
  vec2 p = xy - size*.5;
  // Fourth-order corners meet straight sides with vanishing curvature.
  // Keep genuinely round buttons circular.
  float halfSide = .5*min(size.x,size.y);
  bool roundButton = halfSide <= 1.005*radius;
  float corner = min(halfSide, roundButton ? radius : radius*1.65);
  vec2 q = abs(p) - size*.5 + corner;
  vec2 a = max(q, 0.) / max(corner, 1.);
  float arc = roundButton ? length(a) : sqrt(length(a*a));
  float depth = (corner*(1.-arc) - min(max(q.x,q.y),0.)) / density;
  if (depth < 0.) { gl_FragColor = vec4(0.); return; }
  vec2 normal = roundButton ? a : a*a*a;
  if (max(q.x,q.y) <= 0.) normal = q.x > q.y ? vec2(1.,0.) : vec2(0.,1.);
  vec2 n = sign(p)*normal/max(length(normal),.00001);

  float width = clamp(.23*min(size.x,size.y)/density, 7., 18.);
  float t = clamp(1.-depth/width,0.,1.);
  float rim = t*t*t*t*(35.+t*(-84.+t*(70.-20.*t)));
  // The composer is live glass. Only its rolled lip samples the photograph;
  // the clear centre transmits the moving, browser-blurred chat underneath.
  float travel = dock ? width*(2.35*rim - .48*sin(3.14159*t)) : width*1.42*rim;
  vec2 bend = n*travel*density + p*.024;
  vec2 uv = (scene.xy + xy - bend)/scene.z;
  vec2 split = n*rim*.72*density/scene.z;
  vec3 rgb = vec3(texture2D(photo,uv+split).r, texture2D(photo,uv).g, texture2D(photo,uv-split).b);
  // Soften the centre only. The text itself is drawn separately by the browser.
  vec2 d = vec2(2.6,1.5)*density/scene.z;
  vec3 frost = (texture2D(photo,uv+d).rgb + texture2D(photo,uv-d).rgb
              + texture2D(photo,uv+vec2(d.y,-d.x)).rgb + texture2D(photo,uv-vec2(d.y,-d.x)).rgb)*.25;
  rgb = mix(rgb,frost,.82*(1.-rim));
  float light = dot(n,vec2(-.53,-.848));
  float glint = .19 + .81*pow(max(light,0.),3.) + .61*pow(max(-light,0.),5.);
  float edge = exp(-1.4*depth*depth);
  rgb = mix(rgb,vec3(.92,.97,1.),.34*(1.-rim));
  rgb *= 1.-(.065-.055*light)*rim-.055*rim*(1.-edge);
  rgb = mix(rgb,vec3(.99,1.,1.),glint*(.94*edge+.28*rim));
  float fade = smoothstep(0.,.018,min(uv.x,1.-uv.x));
  if (dock) {
    float bevel = smoothstep(0.,.72,t);
    float highlight = exp(-pow(abs(depth-1.15),2.)*1.25);
    rgb = mix(rgb,vec3(1.),highlight*(.32+.66*glint));
    rgb *= 1.-.12*exp(-pow(abs(depth-3.2),2.)*.35);
    gl_FragColor = vec4(rgb,bevel*fade);
  } else gl_FragColor = vec4(rgb, (.70+.29*rim)*fade);
}`;

function createLens() {
  const gpu = textureProgram(document.createElement("canvas"), fragment);
  if (!gpu) return;
  const { gl, program } = gpu;
  gl.canvas.addEventListener("webglcontextlost", () => {
    if (lens?.gl !== gl) return;
    lens = null;
    document.querySelectorAll(".lens").forEach(el => el.remove());
  });
  const [size, scene, radius, density, dock] = ["size","scene","radius","density","dock"].map(k => gl.getUniformLocation(program,k));
  return {
    gl,
    upload(image) {
      gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,image);
    },
    draw(ctx, r, x, y, side, scale, isDock) {
      const {width:w,height:h} = ctx.canvas;
      if (gl.canvas.width < w) gl.canvas.width = w;
      if (gl.canvas.height < h) gl.canvas.height = h;
      gl.viewport(0,0,w,h);
      gl.uniform2f(size,w,h);
      gl.uniform3f(scene,x*scale,y*scale,side*scale);
      gl.uniform1f(density,scale);
      gl.uniform1i(dock,isDock ? 1 : 0);
      gl.uniform1f(radius,Math.min(r*scale,w/2,h/2));
      gl.drawArrays(gl.TRIANGLES,0,3);
      ctx.drawImage(gl.canvas,0,gl.canvas.height-h,w,h,0,0,w,h);
    }
  };
}

let lens, frame;
let revision = 0;
const painted = new WeakMap();
const photo = new Image();
function render() {
  frame = 0;
  if (document.hidden || !lens || !photo.naturalWidth || !root.hasAttribute("data-aero")) return;
  const dialog = document.querySelector("dialog[open]");
  if (dialog) return paint(dialog, panelControls, root, .56);
  const library = document.querySelector("#library:not([hidden])");
  if (library) return paint(library, libraryControls, library, .5);
  const chat = document.querySelector(".chat-panel");
  paint(chat, chatControls, chat, .56, matchMedia("(min-aspect-ratio: 3/2)").matches);
  const drawer = document.querySelector(".sidebar");
  if (drawer && getComputedStyle(drawer).visibility === "visible") {
    paint(drawer, drawerControls, drawer, root.dataset.surfaceStyle === "lagoon" ? .5 : .64);
  }
}

// Match the background-size and position of each independently cropped wallpaper.
function paint(container, controls, surface, anchor, wide = false) {
  const box = surface.getBoundingClientRect();
  const size = wide ? box.height : Math.max(box.width, box.height);
  const left = box.left + (box.width - size) * (wide ? 1 : anchor);
  const top = box.top + (box.height - size) / 2;
  // Read layout together before inserting/resizing any canvases.
  const scale = Math.min(window.devicePixelRatio || 1, 2);
  const panes = [...container.querySelectorAll(controls)].map(pane => {
    const bounds = pane.getBoundingClientRect();
    if (!bounds.height || !bounds.width || bounds.bottom < 0 || bounds.top > innerHeight) return null;
    const corner = getComputedStyle(pane).borderTopLeftRadius;
    const radius = corner.endsWith("%") ? Math.min(bounds.width,bounds.height)*parseFloat(corner)/100 : parseFloat(corner);
    return {pane,bounds,radius};
  }).filter(Boolean);
  for (const { pane, bounds, radius } of panes) {
    let canvas = pane.querySelector(":scope > .lens");
    if (!canvas) {
      canvas = document.createElement("canvas");
      canvas.className = "lens";
      canvas.ariaHidden = "true";
      pane.append(canvas);
    }
    const width = Math.round(bounds.width*scale), height = Math.round(bounds.height*scale);
    const signature = [width, height, radius, bounds.left - left, bounds.top - top, size, scale, revision].join(",");
    if (painted.get(canvas) === signature) continue;
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) { canvas.remove(); continue; }
    ctx.clearRect(0, 0, width, height);
    lens.draw(ctx, radius,
      bounds.left - left, bounds.top - top, size, scale, pane.matches(".composer-box"));
    painted.set(canvas, signature);
  }
}

function schedule() {
  if (!document.hidden && root.hasAttribute("data-aero") && lens && photo.complete && !frame) frame = requestAnimationFrame(render);
}

export function initGlass() {
  let style;
  function loadScene() {
    if (style === root.dataset.surfaceStyle) return;
    style = root.dataset.surfaceStyle;
    document.querySelectorAll(".lens").forEach(el => el.remove());
    if (!root.hasAttribute("data-aero")) {
      return;
    }
    lens ??= createLens();
    if (lens) photo.src = wallpaper(style);
  }
  photo.onload = () => {
    revision++;
    lens?.upload(photo);
    schedule();
  };
  loadScene();
  const sceneObserver = new MutationObserver(loadScene);
  sceneObserver.observe(root, { attributeFilter: ["data-surface-style"] });
  const controller = new AbortController();
  const { signal } = controller;
  const sizes = new ResizeObserver(schedule);
  sizes.observe(document.querySelector(".chat-panel"));
  // Async panels replace controls after opening. Ignore our own canvas writes.
  const changes = new MutationObserver(records => {
    if (records.some(r => r.type === "attributes" ||
      [...r.addedNodes].some(n => n.nodeType === 1 && !n.classList.contains("lens")))) schedule();
  });
  changes.observe(document.querySelector(".topbar"), { subtree:true, attributes:true, attributeFilter:["hidden"] });
  changes.observe(document.querySelector(".sidebar"), { attributeFilter: ["class"] });
  changes.observe(document.querySelector("#library"), { subtree:true, attributeFilter:["hidden"] });
  changes.observe(document.querySelector("#manualMode"), { attributeFilter:["aria-pressed"] });
  touch.addEventListener("change", bindScroll, { signal });
  for (const pane of document.querySelectorAll("dialog,.composer-box")) {
    sizes.observe(pane);
    changes.observe(pane, { childList: pane.matches("dialog"), subtree: true, attributeFilter: ["open", "hidden"] });
  }
  window.addEventListener("resize", schedule, { signal });
  document.addEventListener("visibilitychange", schedule, { signal });
  function scrollPane(event) {
    if (event.target.closest?.("dialog[open],.drawer-scroll")) schedule();
  }
  function bindScroll() {
    document.removeEventListener("scroll", scrollPane, true);
    document.removeEventListener("scrollend", scrollPane, true);
    document.addEventListener(touch.matches ? "scrollend" : "scroll", scrollPane, { capture:true, signal });
  }
  bindScroll();
  document.addEventListener("transitionend", e => {
    if (e.propertyName === "transform" && e.target.matches(".sidebar")) schedule();
  }, { signal });
  document.addEventListener("animationend", e => {
    if (e.animationName === "sheet-in" || e.animationName === "appear" && e.target.hasAttribute("data-pane")) schedule();
  }, { signal });
  return () => {
    if (signal.aborted) return;
    controller.abort();
    sceneObserver.disconnect();
    sizes.disconnect();
    changes.disconnect();
    cancelAnimationFrame(frame);
    frame = 0;
    photo.onload = null;
    photo.removeAttribute("src");
    lens?.gl.getExtension("WEBGL_lose_context")?.loseContext();
    lens = null;
    document.querySelectorAll(".lens").forEach(el => el.remove());
  };
}
