// Keep each editor mounted so switching sections preserves unsaved fields.
export function panel(dialog, names) {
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
