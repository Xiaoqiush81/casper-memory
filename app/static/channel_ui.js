import { api } from "./ui.js";
import { enhanceChoices } from "./choices.js?v=77";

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

let catalog;
function models() {
  catalog ??= api("/api/codex-settings").then(data => data.models)
    .catch(error => { catalog = null; throw error; });
  return catalog;
}

// QQ and linked people edit the same per-contact Codex settings.
export function collaboration(host, saved, projects, group = false) {
  const hint = el("small");
  host.replaceChildren();
  function picker(title, initial, fallback) {
    const label = el("label", title), select = el("select");
    select.setAttribute("aria-label", title);
    select.append(new Option(fallback, ""));
    if (initial) select.add(new Option(initial, initial));
    select.value = initial || "";
    label.append(select);
    host.append(label);
    models().then(items => {
      if (!items.length) throw new Error("empty catalog");
      const current = select.value;
      const options = items.map(({name, id}) => new Option(name || id, id));
      if (current && !items.some(m => m.id === current)) options.push(new Option(current, current));
      select.replaceChildren(new Option(fallback, ""), ...options);
      select.value = current;
      select.dispatchEvent(new Event("change"));
    }).catch(() => { catalog = null; hint.textContent = "模型列表没加载好，保留原设置。重新打开编辑页可重试。"; });
    return select;
  }
  const chat = picker("聊天模型", saved.model, "跟随本机 Codex");
  const selected = [saved.workspace, ...(saved.extra_workspaces || [])].filter(Boolean);
  const boxes = [];
  let worker;
  if (!group) {
    host.append(el("strong","允许委派的项目"),el("small","可多选，第一项是工作目录。全不选就只能聊天。"));
    for (const name of new Set([...selected, ...projects])) {
      const label = el("label", name + (projects.includes(name) ? "" : "（已移走，请取消）"));
      const box = el("input");
      box.type = "checkbox";
      box.value = name;
      box.checked = selected.includes(name);
      boxes.push(box);
      label.prepend(box);
      host.append(label);
    }
    if (!boxes.length) host.append(el("small","本机协作目录里还没有项目。"));
    worker = picker("派工模型", saved.worker_model, "跟随聊天模型");
    host.append(el("small","好友私聊用 /委派 加任务内容，可在所选副本里运行命令。用 /任务 查看进展。只给信任的人开放，限制写入范围不会隔离所有读取。"));
  }
  host.append(el("small","都使用本机 Codex。切换模型沿用已开启的会话记录和已核对记忆，不会读取主号私人记忆。"), hint);
  enhanceChoices(host);
  return () => {
    const [workspace = "", ...extra_workspaces] = boxes.filter(b => b.checked).map(b => b.value);
    return { model: chat.value, worker_model: worker?.value || "", workspace, extra_workspaces };
  };
}
