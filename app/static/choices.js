import { $ } from "./ui.js";

const menu = $("#choiceMenu");
const list = $("#choiceList");
const search = $("#choiceSearch");
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
let active;

function close(restore = false) {
  if (!active) return;
  const select = active;
  active = null;
  select.parentElement.querySelector(".choice-trigger").setAttribute("aria-expanded", "false");
  menu.inert = true;
  for (const animation of menu.getAnimations()) animation.cancel();
  const hide = () => {
    if (active) return;
    list.style.removeProperty("--cursor-y");
    list.style.removeProperty("--cursor-height");
    if (menu.showPopover && menu.matches(":popover-open")) menu.hidePopover();
    menu.hidden = true;
    list.replaceChildren();
  };
  if (!reduced.matches && menu.isConnected && !menu.hidden && !menu.closest("dialog:not([open])")) {
    menu.animate([
      { opacity: 1 },
      { opacity: 0, transform: "scale(.96)" },
    ], { duration: 140, easing: "ease-out" }).onfinish = hide;
  } else hide();
  if (restore) select.parentElement.querySelector(".choice-trigger").focus({ preventScroll: true });
}

function toggle(select) {
  if (select === active) return close(true);
  close();
  if (!select.disabled) openChoices(select);
}

document.addEventListener("click", event => {
  if (active && !menu.contains(event.target) && !active.parentElement?.contains(event.target)) close();
}, true);
document.addEventListener("close", event => {
  if (event.target.contains(menu)) close();
}, true);
document.addEventListener("keydown", event => {
  if (!active) return;
  if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    close(true);
  } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    const rows = [...list.querySelectorAll("button:enabled:not([hidden])")];
    const index = rows.indexOf(document.activeElement);
    rows[event.key === "ArrowDown" ? index + 1 : index - 1]?.focus();
  } else if (event.target === search && event.key === "Enter" && !event.isComposing) {
    event.preventDefault();
    list.querySelector("button:enabled:not([hidden])")?.click();
  }
}, true);
document.addEventListener("focusin", event => {
  // Pointer focus precedes click. Collapsing here would move the tapped button.
  if (active && !active.parentElement?.contains(event.target) && !menu.contains(event.target)
      && event.target.matches(":focus-visible")) close();
});

// Keep the select as the source of truth, including programmatic values and form resets.
export function enhanceChoices(root) {
  for (const select of root.querySelectorAll("select")) {
    const field = document.createElement("span");
    field.className = "choice-field";
    select.replaceWith(field);
    // Put the real button first so label activation can't open the native picker.
    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "choice-trigger";
    trigger.disabled = select.disabled;
    trigger.setAttribute("aria-expanded", "false");
    trigger.setAttribute("aria-controls", menu.id);
    field.append(trigger, select);
    select.inert = true;
    select.tabIndex = -1;
    const title = select.getAttribute("aria-label") || field.closest("label")?.firstElementChild?.textContent || "选择";
    const describe = () => trigger.setAttribute("aria-label", title + " " + (select.selectedOptions[0]?.label || ""));
    describe();
    trigger.onfocus = describe;
    select.addEventListener("change", describe);
    trigger.onclick = () => toggle(select);
    trigger.onkeydown = event => {
      if (event.key === "ArrowDown" && !active) {
        event.preventDefault();
        toggle(select);
      }
    };
  }
}

// Position in the top layer, independent of panel scrolling and transforms.
function positionMenu() {
  if (!active) return;
  const anchor = active.parentElement?.getBoundingClientRect();
  if (!anchor?.width) return close();
  const view = window.visualViewport;
  const top = (view?.offsetTop || 0) + 12;
  const bottom = top + (view?.height || innerHeight) - 24;
  const width = Math.min(innerWidth - 24, Math.max(222, anchor.width));
  menu.style.width = width + "px";
  menu.style.left = Math.max(12, Math.min(anchor.left, innerWidth - width - 12)) + "px";
  const below = bottom - anchor.bottom - 7;
  const above = anchor.top - top - 7;
  const up = below < Math.min(240, menu.scrollHeight) && above > below;
  menu.style.maxHeight = Math.max(130, up ? above : below) + "px";
  const y = up ? anchor.top - 7 - menu.offsetHeight : anchor.bottom + 7;
  menu.style.top = Math.max(top, Math.min(y, bottom - menu.offsetHeight)) + "px";
  menu.style.transformOrigin = up ? "bottom" : "top";
}

window.visualViewport?.addEventListener("resize", positionMenu);
window.visualViewport?.addEventListener("scroll", positionMenu);
window.addEventListener("resize", positionMenu);
document.addEventListener("scroll", event => {
  if (active && event.target !== document && event.target.contains(active)) close();
}, true);

function openChoices(select) {
  active = select;
  const title = select.getAttribute("aria-label") || select.closest("label")?.firstElementChild?.textContent || "选择";
  const field = select.parentElement;
  (field.closest("dialog") || document.body).append(menu);
  for (const animation of menu.getAnimations()) animation.cancel();
  menu.inert = false;
  menu.hidden = false;
  field.querySelector(".choice-trigger").setAttribute("aria-expanded", "true");
  menu.setAttribute("aria-label", title);
  search.hidden = select.options.length < 8;
  search.placeholder = "搜索 " + title;
  search.value = "";
  $("#choiceEmpty").hidden = true;
  list.replaceChildren(...Array.from(select.options, option => {
    const row = document.createElement("button");
    row.type = "button";
    row.textContent = option.label;
    row.disabled = option.disabled;
    row.setAttribute("aria-pressed", String(option.selected));
    row.onclick = () => {
      close(true);
      if (option.closest("select") !== select || select.disabled || option.disabled) return;
      const changed = select.selectedIndex !== option.index;
      select.selectedIndex = option.index;
      if (changed) {
        if (!reduced.matches) field.animate([
          { scale: ".975 1.025" }, { scale: "1.014 .975", offset: .45 }, { scale: "1" },
        ], {duration: 320, easing: "ease-out"});
        select.dispatchEvent(new Event("input", { bubbles: true }));
        select.dispatchEvent(new Event("change", { bubbles: true }));
      }
    };
    return row;
  }));
  list.style.removeProperty("--cursor-height");
  menu.removeAttribute("style");
  menu.showPopover?.();
  positionMenu();
  const current = list.querySelector('[aria-pressed="true"]') || list.firstElementChild;
  current?.focus({ preventScroll: true });
  if (current) list.scrollTop = current.offsetTop - (list.clientHeight - current.offsetHeight) / 2;
  if (!reduced.matches) menu.animate([
    { opacity: 0, transform: "scale(.96,.89)" },
    { opacity: 1, transform: "scale(1.005,1.014)", offset: .72 },
    { transform: "scale(1)" },
  ], { duration: 245, easing: "cubic-bezier(.22,.75,.3,1)" });
}

// One moving light beneath the rows. The checkmark still identifies the saved value.
function follow(row) {
  if (!row || row.disabled || row.hidden) return;
  list.style.setProperty("--cursor-y", row.offsetTop + "px");
  list.style.setProperty("--cursor-height", row.offsetHeight + "px");
}
list.onfocusin = event => follow(event.target.closest("button"));
list.onpointerover = event => follow(event.target.closest("button"));
list.onpointerleave = () => follow(list.querySelector('[aria-pressed=true]:not([hidden])'));

search.oninput = () => {
  list.style.removeProperty("--cursor-height");
  const term = search.value.trim().toLowerCase();
  for (const row of list.children) row.hidden = !row.textContent.toLowerCase().includes(term);
  $("#choiceEmpty").hidden = !!list.querySelector("button:not([hidden])");
  positionMenu();
};
