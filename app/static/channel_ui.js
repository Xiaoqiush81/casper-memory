export function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
export function button(text, fn) {
  const node = el("button", text, "ghost");
  node.type = "button";
  node.onclick = fn;
  return node;
}
