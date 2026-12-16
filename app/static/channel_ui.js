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
  const boxes = [];
  let role, worker, workerEffort;
  if (!group) {
    role = picker("好友身份", "", "普通好友");
    role.add(new Option("可信协作者", "trusted"));
    if (selected.length && !saved.trusted) role.add(new Option("保留原授权", "legacy"));
    role.value = saved.trusted ? "trusted" : selected.length ? "legacy" : "";
    const scope = el("div", null, "collaboration");
    const legacy = el("small");
    const rights = {commit:"本地提交",push:"协作分支",publish:"主线和新分支"};
    legacy.textContent = "沿用原权限，不自动升级。" + selected.map(name =>
      name + " · " + (rights[saved.git_access?.[name]] || "只改代码")).join("，")
      + (saved.deliverables ? "。可回传文件。" : "。不回传文件。");
    const all = button("全选当前项目", () => {
      for (const box of boxes) box.checked = projects.includes(box.value);
    });
    scope.append(el("strong","工作范围"), all);
    for (const name of new Set([...selected, ...projects])) {
      const label = el("label", name + (projects.includes(name) ? "" : "（已移走，请取消）"));
      const box = el("input");
      box.type = "checkbox";
      box.value = name;
      box.checked = selected.includes(name);
      boxes.push(box);
      label.prepend(box);
      scope.append(label);
    }
    all.hidden = !projects.length;
    scope.append(el("small", projects.length
      ? "可运行本机命令、改代码、提交、用本机 Git 身份推送主线和新分支" + (outputLimit ? "、回传成果" : "") + "。只给信任的人开放，项目范围不能隔离所有文件读取。"
      : "本机还没有可选的协作项目。"));
    host.append(scope, legacy);
    worker = picker("派工模型", saved.worker_model, "跟随聊天模型");
    workerEffort = picker("派工推理强度", saved.worker_reasoning_effort, "跟随聊天");
    const help = el("small","私聊可以直接说任务，也能用 /委派 指定开工。发 /任务 查进度。");
    host.append(help);
    role.onchange = () => {
      scope.hidden = role.value !== "trusted";
      legacy.hidden = role.value !== "legacy";
      worker.closest("label").hidden = workerEffort.closest("label").hidden = help.hidden = !role.value;
    };
    role.onchange();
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
    const trusted = role?.value === "trusted", legacy = role?.value === "legacy";
    const names = trusted ? boxes.filter(b => b.checked).map(b => b.value) : legacy ? selected : [];
    if (trusted && !names.length) {
      hint.textContent = "请先给可信协作者选择项目。";
      hint.scrollIntoView({block:"nearest"});
      return null;
    }
    const [workspace = "", ...extra_workspaces] = names;
    return { trusted, git_access: legacy ? saved.git_access || {} : {}, deliverables: legacy && !!saved.deliverables,
      model: chat.value, reasoning_effort: chatEffort.value, worker_model: worker?.value || "",
      worker_reasoning_effort: workerEffort?.value || "", workspace, extra_workspaces };
  };
}
