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
  const ripple = document.getElementById("waterEnabled");
  const light = document.getElementById("lightEnabled");
  const lens = document.getElementById("glassEnabled");
  const hint = document.getElementById("effectHint");
  const water = optionalEffect(async () => {
    const { bindWater } = await import("./water.js?v=82");
    return () => bindWater(document.querySelector(".chat-panel"), () => light.checked);
  });
  const glass = optionalEffect(async () => (await import("./glass.js?v=81")).initGlass);
  function sync() {
    const aero = root.hasAttribute("data-aero");
    const moving = aero && !reduced.matches;
    ripple.disabled = !moving;
    light.disabled = !moving || !ripple.checked;
    lens.disabled = !aero || coarse.matches;
    root.toggleAttribute("data-water-off", !ripple.checked);
    water(moving && ripple.checked);
    glass(!lens.disabled && lens.checked);
    hint.textContent = !aero ? "切换到晴氧湾或水色未来可用。"
      : reduced.matches ? "系统已开启减少动态效果，水面暂停。"
      : !ripple.checked ? "互动水面已关闭，水下光影随之暂停。"
      : coarse.matches ? "触屏使用轻量玻璃。点按或划动聊天背景可拨水。"
      : "点按或拖动聊天背景可拨水。水下光影需要 WebGL。";
  }
  for (const control of [ripple, light, lens]) {
    const key = "casper-device-" + control.id;
    try { control.checked = localStorage.getItem(key) !== "off"; } catch {}
    control.onchange = () => {
      sync();
      try { localStorage.setItem(key, control.checked ? "on" : "off"); }
      catch { hint.textContent = "浏览器无法保存，这次打开期间仍然有效。"; }
    };
  }
  new MutationObserver(sync).observe(root, {attributeFilter:["data-aero"]});
  reduced.addEventListener("change", sync);
  coarse.addEventListener("change", sync);
  sync();
}
