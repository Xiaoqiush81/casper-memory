// This visitor only sees coordinates. It never captures the pointer or reads messages.
export function visit(panel) {
  const host = document.createElement("div");
  host.className = "whale-visitor";
  host.setAttribute("aria-hidden", "true");
  host.innerHTML = `<svg viewBox="0 0 120 84">
    <defs>
      <linearGradient id="beluga" x2=".2" y2="1">
        <stop stop-color="#fff"/><stop offset=".58" stop-color="#eefaff"/>
        <stop offset="1" stop-color="#99cee5"/>
      </linearGradient>
    </defs>
    <g stroke="#51829b" stroke-width="1.4" stroke-linejoin="round" fill="url(#beluga)">
      <path class="flukes" d="M31 52Q15 35 5 46Q5 53 18 57Q7 61 9 70Q23 71 32 57Z"/>
      <path d="M24 52C44 55 46 19 79 17Q102 15 106 36Q119 41 109 49C102 62 80 67 60 64Q40 62 25 57"/>
      <path d="M66 50Q56 53 54 70Q65 74 76 56"/>
    </g>
    <path fill="#fff" d="M62 29Q77 15 91 23Q78 21 62 29"/>
    <ellipse cx="87" cy="48" rx="6" ry="3" fill="#f7bbc9"/>
    <circle cx="91" cy="40" r="3.4" fill="#153955"/><circle cx="92" cy="39" r="1.1" fill="white"/>
    <path d="M99 46Q104 50 111 45" stroke="#376883" stroke-width="1.6" fill="none"/>
    <g fill="#dcfaff99" stroke="white"><circle cx="101" cy="12" r="4"/><circle cx="111" cy="5" r="2"/></g>
  </svg>`;
  panel.append(host);
  const body = host.querySelector("svg");
  const tail = host.querySelector(".flukes");
  const controller = new AbortController();
  const { signal } = controller;
  function rest() {
    for (const animation of host.getAnimations({ subtree: true })) animation.cancel();
    host.hidden = true;
  }
  rest();
  panel.addEventListener("click", event => {
    if (!event.detail || event.target.closest("button,a,input,textarea,summary,.message > *,.composer,.topbar")) return;
    const rect = panel.getBoundingClientRect();
    if (rect.height < 260) return;
    const x = Math.min(rect.width-48, Math.max(48, event.clientX-rect.left));
    const y = Math.min(rect.height-128, Math.max(96, event.clientY-rect.top));
    const side = x > rect.width/2 ? 1 : -1;
    // Swim from the nearest edge, inspect the tap, then dive under the photo.
    const start = side > 0 ? rect.width+44 : -44;
    const at = (cx,cy) => "translate("+(cx-42)+"px,"+(cy-30)+"px)";
    rest();
    host.hidden = false;
    body.style.scale = -side + " 1";
    tail.animate([{rotate:"-17deg"},{rotate:"20deg"},{rotate:"-17deg"}],
      {duration:510, iterations:6, easing:"ease-in-out"});
    host.animate([
      {transform:at(start,y+46)+" rotate("+side*17+"deg)", opacity:0},
      {transform:at(x+side*38,y-12), opacity:.94, offset:.36},
      {transform:at(x,y)+" rotate("+(-side*8)+"deg)", opacity:1, offset:.57},
      {transform:at(x-side*12,y-5), opacity:.98, offset:.75},
      {transform:at(x-side*60,y+45)+" scale(.54)", opacity:0},
    ], {duration:3100, easing:"ease-in-out"}).onfinish = event => {
      if (event.target.playState === "finished") host.hidden = true;
    };
  }, {signal, passive:true});
  document.addEventListener("visibilitychange",rest,{signal});
  return () => {
    controller.abort();
    rest();
    host.remove();
  };
}
