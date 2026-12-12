import { $ } from "./ui.js";

const dialog = $("#choiceDialog");
const list = $("#choiceList");
const search = $("#choiceSearch");
let active;

// Keep the select as the source of truth, including programmatic values and form resets.
export function enhanceChoices(root) {
  for (const select of root.querySelectorAll("select")) {
    const field = document.createElement("span");
    field.className = "choice-field";
    select.replaceWith(field);
    field.append(select);
    field.onclick = event => {
      event.preventDefault();
      if (!select.disabled) openChoices(select);
    };
    select.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        openChoices(select);
      }
    });
  }
}

function openChoices(select) {
  active = select;
  const title = select.getAttribute("aria-label") || select.labels?.[0]?.firstElementChild?.textContent || "选择";
  $("#choiceTitle").textContent = title;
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
      const changed = select.selectedIndex !== option.index;
      select.selectedIndex = option.index;
      dialog.close();
      if (changed) {
        select.dispatchEvent(new Event("input", { bubbles: true }));
        select.dispatchEvent(new Event("change", { bubbles: true }));
      }
    };
    return row;
  }));
  dialog.showModal();
  const current = list.querySelector('[aria-pressed="true"]') || list.firstElementChild;
  current?.focus({ preventScroll: true });
  current?.scrollIntoView({ block: "nearest" });
}

search.oninput = () => {
  const term = search.value.trim().toLowerCase();
  for (const row of list.children) row.hidden = !row.textContent.toLowerCase().includes(term);
  $("#choiceEmpty").hidden = !!list.querySelector("button:not([hidden])");
};
$("#choiceClose").onclick = () => dialog.close();
dialog.onclick = event => {
  if (event.target !== dialog) return;
  const box = dialog.getBoundingClientRect();
  if (event.clientY < box.top || event.clientY > box.bottom ||
      event.clientX < box.left || event.clientX > box.right) dialog.close();
};
dialog.onclose = () => {
  if (dialog.open) return;
  list.replaceChildren();
  active.focus({ preventScroll: true });
  active = null;
};
