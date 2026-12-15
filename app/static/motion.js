const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const pages = new WeakMap();

export function enterPage(element, back = false) {
  pages.get(element)?.cancel();
  if (reduced.matches) return;
  pages.set(element, element.animate([
    { opacity: .35, translate: back ? "-24px" : "24px" },
    { opacity: 1, translate: "0px" },
  ], { duration: 220, easing: "cubic-bezier(.2,.78,.24,1)" }));
}

// A short drag stretches the drop without taking over vertical scrolling.
export function bindOrb(orb, input) {
  let grip;
  let rebound;
  orb.onclick = event => {
    if (!event.detail || !grip?.dragged) input.focus();
  };
  orb.onpointerdown = event => {
    if (!event.isPrimary || event.button !== 0) return;
    grip = null;
    if (reduced.matches || !document.documentElement.hasAttribute("data-aero")) return;
    rebound?.cancel();
    grip = { x: event.clientX, y: event.clientY };
    orb.setPointerCapture(event.pointerId);
  };
  orb.onpointermove = event => {
    if (!grip || !orb.hasPointerCapture(event.pointerId)) return;
    const dx = event.clientX - grip.x;
    const dy = event.clientY - grip.y;
    const distance = Math.hypot(dx, dy);
    if (distance < 6 && !grip.dragged) return;
    grip.dragged = true;
    const pull = 32 / (distance + 48);
    orb.style.translate = dx * pull + "px " + dy * pull + "px";
  };
  orb.onlostpointercapture = event => {
    if (!grip || !event.isPrimary) return;
    const start = orb.style.translate || "0px 4px";
    orb.style.translate = "";
    if (reduced.matches) return;
    rebound = orb.animate([
      { translate: start, transform: "scale(1.1,.9)" },
      { translate: "0px", transform: "scale(.94,1.06)", offset: .38 },
      { transform: "scale(1.025,.975)", offset: .7 },
      { translate: "0px", transform: "scale(1)" },
    ], { duration: 390, easing: "ease-out" });
  };
}

// Reuse the same glass highlight at every radius instead of rebuilding gradients per frame.
function glassDrop() {
  const sprite = document.createElement("canvas");
  sprite.width = sprite.height = 48;
  const ctx = sprite.getContext("2d");
  const glass = ctx.createRadialGradient(24, 24, 0, 24, 24, 24);
  glass.addColorStop(0, "#dffaff15");
  glass.addColorStop(.74, "#55d8fd66");
  glass.addColorStop(1, "#ffffffef");
  ctx.fillStyle = glass;
  ctx.beginPath();
  ctx.arc(24, 24, 24, 0, Math.PI * 2);
  ctx.fill();
  ctx.beginPath();
  ctx.arc(24, 24, 17, 3.65, 4.76);
  ctx.strokeStyle = "white";
  ctx.lineWidth = 3;
  ctx.stroke();
  return sprite;
}

let drop;
// One local patch, even when several droplets are tapped in quick succession.
export function bindRipples(surface) {
  let frame;
  const canvas = document.createElement("canvas");
  canvas.className = "water-light";
  canvas.setAttribute("aria-hidden", "true");

  surface.addEventListener("click", event => {
    if (reduced.matches || document.documentElement.hasAttribute("data-water-off") || document.documentElement.dataset.surfaceStyle !== "lagoon") return;
    drop ??= glassDrop();
    const bounds = surface.getBoundingClientRect();
    const x = event.detail ? event.clientX - bounds.left : bounds.width / 2;
    const y = event.detail ? event.clientY - bounds.top : bounds.height / 2;
    cancelAnimationFrame(frame);
    const ratio = Math.min(devicePixelRatio, 1.5);
    const size = Math.round(320 * ratio);
    if (canvas.width !== size) canvas.width = canvas.height = size;
    canvas.style.left = x - 160 + "px";
    canvas.style.top = y - 210 + "px";
    surface.append(canvas);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 160 * ratio, 210 * ratio);
    const started = performance.now();

    function draw(now) {
      const t = Math.max(0, (now - started) / 1150);
      if (t >= 1 || reduced.matches || document.hidden || surface.hidden || document.documentElement.dataset.surfaceStyle !== "lagoon") {
        canvas.remove();
        return;
      }
      ctx.clearRect(-160, -210, 320, 320);
      for (const delay of [0, .13, .26]) {
        const age = (t - delay) / .74;
        if (age <= 0 || age >= 1) continue;
        const radius = 145 * (1 - (1 - age) ** 2);
        ctx.globalAlpha = (1 - age) ** 1.5;
        ctx.beginPath();
        ctx.ellipse(0, 0, radius, radius * .39, 0, 0, Math.PI * 2);
        ctx.strokeStyle = "#008fc762";
        ctx.lineWidth = 5;
        ctx.stroke();
        ctx.strokeStyle = "white";
        ctx.lineWidth = 2;
        ctx.stroke();
      }
      for (let i = 0; i < 9; i++) {
        const a = i * 2.4;
        const dx = Math.sin(a) * (1 - Math.exp(-5 * t)) * 98 + Math.sin(a + t * 7) * 8;
        const dy = -t * (105 + 63 * Math.cos(a)) - 22 * Math.sin(t * Math.PI);
        const radius = (4 + i % 4 * 3) * Math.min(1, t * 10);
        ctx.globalAlpha = Math.min(1, 3 * (1 - t));
        ctx.drawImage(drop, dx - radius, dy - radius, radius * 2, radius * 2);
      }
      frame = requestAnimationFrame(draw);
    }
    frame = requestAnimationFrame(draw);
  });
}

// Delegate once so async rows, file labels and keyboard activation share the same release.
export function bindFeedback() {
  const releases = new WeakMap();
  const gel = ".primary, .send-button, #newChat, #manualMode, #attachButton, #quickChat";
  // A modal can inherit keyboard focus styling even after a touch.
  const root = document.documentElement;
  document.addEventListener("keydown", e => {
    if (!e.metaKey && !e.altKey && !e.ctrlKey) root.removeAttribute("data-pointer");
  }, true);
  // Sample the contact once. Native :active handles lift, cancellation and scrolling.
  document.addEventListener("pointerdown", event => {
    root.toggleAttribute("data-pointer", true);
    if (reduced.matches || !event.isPrimary || event.button !== 0) return;
    const hit = event.target.closest(gel + ", .composer-box");
    if (!hit || hit.disabled || hit.getAttribute("aria-busy") === "true") return;
    releases.get(hit)?.cancel();
    const box = hit.getBoundingClientRect();
    const x = Math.max(0, Math.min(1, (event.clientX-box.left)/box.width));
    const y = Math.max(0, Math.min(1, (event.clientY-box.top)/box.height));
    hit.style.setProperty("--contact", x*100 + "% " + y*100 + "%");
    hit.style.setProperty("--tilt", (x-.5)*Math.min(7, 420/box.width) + "deg");
  }, {passive:true, capture:true});
  document.addEventListener("click", event => {
    if (reduced.matches) return;
    const hit = event.target.closest("button, summary, a[href], .file-button, input[type=checkbox], input[type=radio]");
    if (!hit || hit.matches(":disabled, .orb, .sidebar-backdrop, .choice-trigger, [aria-busy=true]")) return;
    releases.get(hit)?.cancel();
    const compact = hit.matches(".plain, .icon-button, .send-button, input, .message-action, .reply-toggle");
    const soft = hit.matches(gel);
    const animation = hit.animate(soft ? [
      { scale: "1.025 .9" },
      { scale: ".975 1.065", offset: .35 },
      { scale: "1.01 .984", offset: .68 },
      { scale: "1" },
    ] : [
      { scale: compact ? ".91" : ".98 .95" },
      { scale: compact ? "1.055" : "1.008 1.025", offset: .51 },
      { scale: "1" },
    ], { duration: soft ? 365 : 275, easing: "cubic-bezier(.25,.7,.36,1)" });
    releases.set(hit,animation);
  }, true);
}
