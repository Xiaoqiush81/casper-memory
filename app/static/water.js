import { textureProgram, wallpaper } from "./texture.js?v=81";

// A finite packet of travelling waves. Add slopes before sampling the photo,
// so intersecting wakes refract the same pixel together.
const fragment = `
precision highp float;
uniform sampler2D photo;
uniform vec2 size;
uniform vec3 scene;
uniform vec4 drops[6];
uniform int count;
uniform bool caustics;
void main() {
  vec2 p = vec2(gl_FragCoord.x, size.y-gl_FragCoord.y);
  vec2 slope = vec2(0.);
  float crest = 0.;
  for (int i=0; i<6; i++) {
    if (i>=count) break;
    vec4 drop = drops[i];
    vec2 d = p-drop.xy;
    float r = length(d);
    float phase = r - drop.z;
    if (abs(phase)>80.) continue;
    float w = drop.w * (1.-smoothstep(0.,80.,abs(phase))) * smoothstep(0.,14.,r);
    slope += d/max(r,1.) * sin(phase*.163) * w;
    crest += cos(phase*.163) * w;
  }
  float power = min(1.,length(slope)+abs(crest));
  if (power < .001) { gl_FragColor = vec4(0.); return; }
  vec2 uv = (p+scene.xy-13.*slope)/scene.z;
  float alpha = smoothstep(0.,.36,power)*smoothstep(0.,.13,uv.x);
  vec3 rgb = texture2D(photo,uv).rgb;
  float glint = max(0.,crest*.82+dot(slope,vec2(-.52,-.46)));
  rgb += vec3(.42,.53,.59)*glint*glint - vec3(.24,.15,.10)*max(0.,-crest);
  // Narrow bands of focused light drift with the local surface normal.
  if (caustics) {
    vec2 q = p*.041 + slope*.83;
    q += .66*sin(q.yx*1.43 + vec2(.71,-.92)*crest);
    float field = sin(q.x)+sin(q.y)+.72*sin(q.x-q.y*.86);
    float line = 1.-smoothstep(.015,.23,abs(field));
    rgb += vec3(.32,.49,.5)*line*power;
  }
  gl_FragColor = vec4(clamp(rgb,0.,1.)*alpha,alpha);
}`;

function renderer(canvas) {
  const gpu = textureProgram(canvas, fragment, true);
  if (!gpu) return;
  const { gl, program } = gpu;
  const loc = key => gl.getUniformLocation(program, key);
  const size = loc("size"), scene = loc("scene"), drops = loc("drops[0]"), count = loc("count");
  const caustics = loc("caustics");
  const values = new Float32Array(24);
  let loaded;
  return (image, waves, width, height, wide, light) => {
    if (loaded !== image) {
      gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,image);
      loaded = image;
    }
    const side = wide ? height : Math.max(width,height);
    const scale = canvas.width / width;
    gl.viewport(0,0,canvas.width,canvas.height);
    gl.uniform2f(size,canvas.width,canvas.height);
    gl.uniform3f(scene,(side-width)*(wide ? 1 : .56)*scale,(side-height)*.5*scale,side*scale);
    let l=width, t=height, r=0, b=0;
    waves.forEach(({x,y,radius,strength},i) => {
      const reach = radius+82;
      l=Math.min(l,x-reach); t=Math.min(t,y-reach);
      r=Math.max(r,x+reach); b=Math.max(b,y+reach);
      values[i*4] = x*scale; values[i*4+1] = y*scale;
      values[i*4+2] = radius*scale; values[i*4+3] = strength;
    });
    gl.uniform4fv(drops,values);
    gl.uniform1i(count,waves.length);
    gl.uniform1i(caustics,light ? 1 : 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.enable(gl.SCISSOR_TEST);
    gl.scissor(Math.floor(l*scale),Math.floor((height-b)*scale),Math.ceil((r-l)*scale)+2,Math.ceil((b-t)*scale)+2);
    gl.drawArrays(gl.TRIANGLES,0,3);
    gl.disable(gl.SCISSOR_TEST);
  };
}

// Browsers without WebGL keep the same input and lifetime, using light only.
function lightRenderer(canvas) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  return (_, waves, width, height) => {
    ctx.clearRect(0,0,width,height);
    for (const {x,y,radius,strength} of waves) {
      ctx.globalAlpha = Math.min(1,strength);
      for (const lag of [0,34,68]) {
        const r = radius-lag;
        if (r < 1) continue;
        ctx.beginPath();
        ctx.arc(x,y,r,0,Math.PI*2);
        ctx.lineWidth = 7;
        ctx.strokeStyle = "#2189ae45";
        ctx.stroke();
        ctx.lineWidth = 2;
        ctx.strokeStyle = "#ffffffee";
        ctx.stroke();
      }
    }
  };
}

export function bindWater(panel, light = () => true, rain = () => false) {
  const root = document.documentElement;
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const wide = matchMedia("(min-aspect-ratio: 3/2)");
  const controller = new AbortController();
  const { signal } = controller;
  const waves = [];
  let canvas, draw, image, frame, box, last;
  function stop() {
    cancelAnimationFrame(frame);
    frame = last = null;
    waves.length = 0;
    if (canvas) canvas.hidden = true;
  }
  function paint(now) {
    frame = null;
    for (let i = waves.length-1; i >= 0; i--) {
      if (now-waves[i].start >= waves[i].life) waves.splice(i,1);
    }
    if (!waves.length || panel.hidden || document.hidden || reduced.matches) return stop();
    for (const wave of waves) {
      const age = (now-wave.start)/wave.life;
      if (age <= 0) {
        wave.radius = wave.strength = 0;
        continue;
      }
      wave.radius = wave.life/1450*244*age*(1.36-.36*age);
      wave.strength = wave.force*(1-age)**1.45;
    }
    if (image?.naturalWidth) {
      canvas.hidden = false;
      draw(image,waves,box.width,box.height,wide.matches,light());
    }
    frame = requestAnimationFrame(paint);
  }
  function disturb(event, force) {
    if (!image || reduced.matches || document.hidden) return;
    if (frame == null) {
      box = panel.getBoundingClientRect();
      if (!box.width || !box.height) return;
      if (canvas.width !== Math.round(box.width)) canvas.width = Math.round(box.width);
      if (canvas.height !== Math.round(box.height)) canvas.height = Math.round(box.height);
    }
    const x = event.clientX-box.left, y = event.clientY-box.top;
    const start = performance.now();
    if (force < 1 && last && (start-last.start < 44 || Math.hypot(x-last.x,y-last.y)<18)) return;
    if (force === 1 && rain()) {
      for (let i=1; i<=3; i++) {
        const angle = Math.random()*Math.PI*2;
        waves.push({x:x+Math.cos(angle)*32*i, y:y+Math.sin(angle)*32*i,
          start:start+i*158, force:.52, life:740});
      }
    }
    last = {x,y,start,force,life:1450};
    waves.push(last);
    if (waves.length>6) waves.splice(0,waves.length-6);
    frame ??= requestAnimationFrame(paint);
  }
  let style;
  function scene() {
    const next = reduced.matches ? null : root.dataset.surfaceStyle;
    if (style === next) return;
    style = next;
    stop();
    image = null;
    if (reduced.matches || !root.hasAttribute("data-aero")) return;
    if (!canvas) {
      canvas = document.createElement("canvas");
      draw = renderer(canvas);
      if (!draw) {
        canvas = document.createElement("canvas");
        draw = lightRenderer(canvas);
        if (!draw) { canvas = null; return; }
      }
      canvas.className = "chat-water";
      canvas.ariaHidden = "true";
      canvas.hidden = true;
      canvas.addEventListener("webglcontextlost", e => { e.preventDefault(); stop(); image = null; }, {signal});
      canvas.addEventListener("webglcontextrestored", () => { canvas.remove(); canvas = null; style = undefined; scene(); }, {signal});
      panel.prepend(canvas);
    }
    image = new Image();
    image.src = wallpaper(root.dataset.surfaceStyle);
  }
  panel.addEventListener("pointerdown", e => {
    if (!e.button && !e.target.closest("input,textarea,button,a,summary")) disturb(e,1);
  }, {passive:true, signal});
  panel.addEventListener("pointermove", e => {
    if (e.pointerType !== "touch" && e.buttons === 1 && !e.target.closest("textarea,input")) disturb(e,.54);
  }, {passive:true, signal});
  // Safari cancels pointermove when it takes over a scroll. Never block that scroll.
  panel.addEventListener("touchmove", e => {
    if (e.touches.length === 1 && !e.target.closest("textarea,input,button,a")) disturb(e.touches[0],.54);
  }, {passive:true, signal});
  document.addEventListener("visibilitychange", stop, {signal});
  const sizes = new ResizeObserver(stop);
  const styles = new MutationObserver(scene);
  sizes.observe(panel);
  styles.observe(root, {attributeFilter:["data-surface-style"]});
  reduced.addEventListener("change", scene, {signal});
  scene();
  return () => {
    if (signal.aborted) return;
    controller.abort();
    sizes.disconnect();
    styles.disconnect();
    stop();
    canvas?.getContext("webgl")?.getExtension("WEBGL_lose_context")?.loseContext();
    canvas?.remove();
    image = canvas = draw = null;
  };
}
