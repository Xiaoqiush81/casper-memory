import { api, effortNames } from "./ui.js";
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
  catalog ??= api("/api/codex-settings")
    .catch(error => { catalog = null; throw error; });
  return catalog;
}

// QQ and linked people edit the same per-contact Codex settings.
export function collaboration(host, saved, projects, group = false, outputLimit = 0) {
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
    return select;
  }
  const chat = picker("聊天模型", saved.model, "跟随本机 Codex");
  const chatEffort = picker("聊天推理强度", saved.reasoning_effort, "跟随本机");
  const selected = [saved.workspace, ...(saved.extra_workspaces || [])].filter(Boolean);
  const boxes = [], permissions = new Map();
  let worker, workerEffort, outputs;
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
      const access = picker(name + " · Git", "", "只改代码");
      access.add(new Option("允许提交", "commit"));
      access.add(new Option("仅推送协作分支", "push"));
      access.add(new Option("允许推送主线和新分支", "publish"));
      access.value = saved.git_access?.[name] || "";
      const row = access.closest("label");
      row.hidden = !box.checked;
      box.onchange = () => {
        row.hidden = !box.checked;
        if (!box.checked) {
          access.value = "";
          access.dispatchEvent(new Event("change"));
        }
      };
      permissions.set(name, access);
    }
    if (!boxes.length) host.append(el("small","本机协作目录里还没有项目。"));
    if (boxes.length && outputLimit) {
      const label = el("label", "允许把任务成果发回发起委派的私聊");
      outputs = el("input");
      outputs.type = "checkbox";
      outputs.checked = !!saved.deliverables;
      label.append(outputs);
      host.append(label, el("small", "选中项目后生效。好友可要求发报告、图片或 ZIP，最多 " + outputLimit + " 个，合计 16 MB。不会同步到其他账号。"));
    }
    worker = picker("派工模型", saved.worker_model, "跟随聊天模型");
    workerEffort = picker("派工推理强度", saved.worker_reasoning_effort, "跟随聊天");
    host.append(el("small","私聊发 /委派 加任务即可开工。开放主线推送后，好友也可以直接说「把刚才的改动提交并推送」。模型会按要求交付，默认走主线，指定新分支后留在该分支。推送使用本机 Git 身份，包含分支上之前的提交。随时发 /任务 查进度，不占轮数。只给信任的人开放，限制写入范围不会隔离所有读取。"));
  }
  host.append(el("small","都使用本机 Codex。切换模型沿用已开启的会话记录和已核对记忆，不会读取主号私人记忆。"), hint);
  enhanceChoices(host);
  models().then(data => {
    if (!data.models.length) throw new Error("empty catalog");
    const fill = (select, choices, fallback, keepUnknown) => {
      const current = select.value;
      if (current && keepUnknown && !choices.some(o => o.value === current))
        choices.push(new Option(current, current));
      select.replaceChildren(new Option(fallback, ""), ...choices);
      select.value = choices.some(o => o.value === current) ? current : "";
      select.dispatchEvent(new Event("change"));
    };
    for (const select of [chat, worker].filter(Boolean)) {
      fill(select, data.models.map(m => new Option(m.name || m.id, m.id)), select.options[0].text, true);
    }
    const render = () => {
      const chatId = chat.value || data.model;
      const effort = (select, id, fallback) => {
        const levels = data.models.find(m => m.id === id)?.reasoning_efforts;
        fill(select, (levels || []).map(v => new Option(effortNames[v] || v, v)), fallback, !levels);
      };
      effort(chatEffort, chatId, chatId === data.model ? "跟随本机" : "模型默认");
      if (worker) effort(workerEffort, worker.value || chatId,
        !worker.value || worker.value === chatId ? "跟随聊天" : "模型默认");
    };
    chat.addEventListener("change", render);
    worker?.addEventListener("change", render);
    render();
  }).catch(() => { catalog = null; hint.textContent = "模型列表没加载好，保留原设置。重新打开编辑页可重试。"; });
  return () => {
    const [workspace = "", ...extra_workspaces] = boxes.filter(b => b.checked).map(b => b.value);
    const git_access = Object.fromEntries([...permissions].filter(([name,node]) =>
      node.value && (workspace === name || extra_workspaces.includes(name))).map(([name,node]) => [name,node.value]));
    return { git_access, deliverables: !!workspace && !!outputs?.checked, model: chat.value, reasoning_effort: chatEffort.value, worker_model: worker?.value || "",
      worker_reasoning_effort: workerEffort?.value || "", workspace, extra_workspaces };
  };
}
