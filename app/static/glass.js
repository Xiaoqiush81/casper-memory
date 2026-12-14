import { textureProgram, wallpaper } from "./texture.js?v=81";
// Static glass snapshots for desktop controls.
const targets = ".composer-box, .sheet-items > :is(button,label), .provider-card-config .choice-field, .memory-form .choice-field";
const root = document.documentElement;
const fragment = `
precision highp float;
uniform sampler2D photo;
uniform vec2 size;
uniform vec3 scene;
uniform float radius;
void main() {
  vec2 xy = vec2(gl_FragCoord.x, size.y - gl_FragCoord.y);
  vec2 p = xy - size*.5;
  vec2 q = abs(p) - size*.5 + radius;
  float depth = radius - length(max(q,0.)) - min(max(q.x,q.y),0.);
  if (depth < 0.) { gl_FragColor = vec4(0.); return; }

  // Rounded bevel, shallow convex centre and a long wave across the pane.
  vec2 n = sign(p)*normalize(max(q,0.)+.001);
  float rim = exp(-depth*.19);
  vec2 bend = n*rim*26. + p*.052 + sin(p.yx*.057 + p*.018)*1.65;
  vec2 uv = (scene.xy + xy - bend)/scene.z;
  vec3 color = texture2D(photo,uv).rgb;
  float light = dot(n, vec2(-.6,-.8));
  float shine = pow(abs(light),4.)*(.79+.21*light);
  color *= 1. - .25*rim;
  color = mix(color,vec3(1.),shine*(.36*rim+.64*exp(-depth*depth*.6)));
  float fade = smoothstep(0.,.022,min(uv.x,1.-uv.x));
  gl_FragColor = vec4(color, (.36+.61*rim)*fade);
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
  const [size, scene, radius] = ["size","scene","radius"].map(k => gl.getUniformLocation(program,k));
  return {
    gl,
    upload(image) {
      gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,image);
    },
    draw(canvas, r, x, y, side) {
      const {width:w,height:h} = canvas;
      if (gl.canvas.width < w) gl.canvas.width = w;
      if (gl.canvas.height < h) gl.canvas.height = h;
      gl.viewport(0,0,w,h);
      gl.uniform2f(size,w,h);
      gl.uniform3f(scene,x,y,side);
      gl.uniform1f(radius,Math.min(r,w/2,h/2));
      gl.drawArrays(gl.TRIANGLES,0,3);
      canvas.getContext("2d").drawImage(gl.canvas,0,gl.canvas.height-h,w,h,0,0,w,h);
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
  const chat = document.querySelector(".chat-panel");
  const box = (dialog ? root : chat).getBoundingClientRect();
  const wide = !dialog && matchMedia("(min-aspect-ratio: 3/2)").matches;
  const size = wide ? box.height : Math.max(box.width, box.height);
  const left = box.left + (box.width - size) * (wide ? 1 : .56);
  const top = box.top + (box.height - size) / 2;
  // Read layout together before inserting/resizing any canvases.
  const panes = [...(dialog || chat).querySelectorAll(targets)].map(pane => ({
    pane, bounds: pane.getBoundingClientRect(), radius: parseFloat(getComputedStyle(pane).borderTopLeftRadius),
  }));
  for (const { pane, bounds, radius } of panes) {
    if (!bounds.height || !bounds.width || bounds.bottom < 0 || bounds.top > innerHeight) continue;
    let canvas = pane.querySelector(":scope > .lens");
    if (!canvas) {
      canvas = document.createElement("canvas");
      canvas.className = "lens";
      canvas.ariaHidden = "true";
      pane.append(canvas);
    }
    const width = Math.round(bounds.width), height = Math.round(bounds.height);
    const signature = [width, height, radius, bounds.left - left, bounds.top - top, size, revision].join(",");
    if (painted.get(canvas) === signature) continue;
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    canvas.getContext("2d").clearRect(0, 0, width, height);
    lens.draw(canvas, radius,
      bounds.left - left, bounds.top - top, size);
    painted.set(canvas, signature);
  }
}

function schedule() {
  if (!document.hidden && root.hasAttribute("data-aero") && lens && photo.complete && !frame) frame = requestAnimationFrame(render);
}

export function initGlass() {
  // Touch devices keep the CSS glass: no GPU-to-2D copies during panel scrolling.
  if (matchMedia("(pointer: coarse)").matches) return;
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
  const changes = new MutationObserver(schedule);
  for (const pane of document.querySelectorAll("dialog,.composer-box")) {
    sizes.observe(pane);
    changes.observe(pane, { attributes: true, subtree: true, attributeFilter: ["open", "hidden"] });
  }
  window.addEventListener("resize", schedule, { signal });
  document.addEventListener("visibilitychange", schedule, { signal });
  document.addEventListener("scroll", e => {
    if (e.target.closest?.("dialog[open]")) schedule();
  }, { capture: true, signal });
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
