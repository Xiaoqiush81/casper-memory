// Keep each editor mounted so switching sections preserves unsaved fields.
export function panel(dialog, names, onSelect) {
  const tabs = document.createElement("nav");
  tabs.className = "panel-tabs";
  tabs.ariaLabel = dialog.querySelector("h2").textContent;
  tabs.style.setProperty("--count", names.length);
  const panes = dialog.querySelectorAll("[data-pane]");
  function select(name = names[0]) {
    tabs.style.setProperty("--active", names.indexOf(name));
    for (const pane of panes) pane.hidden = pane.dataset.pane !== name;
    for (const button of tabs.children) button.ariaPressed = String(button.textContent === name);
    dialog.scrollTop = 0;
    if (dialog.open) onSelect?.(name);
  }
  for (const name of names) {
    const button = document.createElement("button");
    button.textContent = name;
    button.onclick = () => select(name);
    tabs.append(button);
  }
  dialog.querySelector(".dialog-head").append(tabs);
  select();
  return select;
}

// Keep the dialog and sibling tabs usable. Only the newest read owns this section.
export async function loadSection(target, label, request, render) {
  target.querySelector(":scope > .section-status")?.remove();
  const status = document.createElement("div");
  status.className = "section-status";
  status.setAttribute("role", "status");
  status.textContent = "正在读取" + label + "…";
  target.prepend(status);
  try {
    const data = await request();
    if (status.parentNode !== target) return;
    render(data);
    status.remove();
  } catch (error) {
    if (status.parentNode !== target) return;
    status.textContent = error.message;
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "ghost";
    retry.textContent = "重试";
    retry.onclick = () => loadSection(target, label, request, render);
    status.append(retry);
  }
}
