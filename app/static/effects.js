// Only the most recent enable request may attach a renderer.
export function optionalEffect(load) {
  let active = false, dispose, revision = 0;
  return async enabled => {
    if (active === enabled) return;
    active = enabled;
    const id = ++revision;
    if (!enabled) {
      dispose?.();
      dispose = null;
      return;
    }
    try {
      const mount = await load();
      if (id === revision) dispose = mount();
    } catch (error) {
      if (id === revision) active = false;
      console.warn("效果未启用", error);
    }
  };
}

export function initEffects() {
  const root = document.documentElement;
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const coarse = matchMedia("(pointer: coarse)");
  const water = optionalEffect(async () => {
    const { bindWater } = await import("./water.js?v=81");
    return () => bindWater(document.querySelector(".chat-panel"));
  });
  const glass = optionalEffect(async () => (await import("./glass.js?v=81")).initGlass);
  function sync() {
    const aero = root.hasAttribute("data-aero");
    water(aero && !reduced.matches);
    glass(aero && !coarse.matches);
  }
  new MutationObserver(sync).observe(root, {attributeFilter:["data-aero"]});
  reduced.addEventListener("change", sync);
  coarse.addEventListener("change", sync);
  sync();
}
