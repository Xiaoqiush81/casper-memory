const reduced = matchMedia("(prefers-reduced-motion: reduce)");

export function enterPage(element, back = false) {
  if (reduced.matches) return;
  element.animate([
    { opacity: .35, translate: back ? "-24px" : "24px" },
    { opacity: 1, translate: "0px" },
  ], { duration: 220, easing: "cubic-bezier(.2,.78,.24,1)" });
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
    if (reduced.matches || document.documentElement.dataset.surfaceStyle !== "aero") return;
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
