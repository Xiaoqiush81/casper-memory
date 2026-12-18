import { api, button, el, effortNames, readCodexSettings } from "./ui.js";
import { enhanceChoices } from "./choices.js?v=77";

const repos = "/api/channels/people/repositories";

function projectPicker(scope, selected, projects, boxes) {
  const box = el("details"), inner = el("div", null, "collaboration");
  box.append(el("summary", "限定到特定项目目录（可选，不选则全开）"), inner);
  const list = el("div", null, "projectList"), status = el("small");
  const search = el("input");
  search.type = "search";
  search.placeholder = "搜索仓库名或作者";
  search.setAttribute("aria-label", search.placeholder);
  search.hidden = true;
  search.onkeydown = event => { if (event.key === "Enter") event.preventDefault(); };
  const all = button("全选本机项目", () => {
    const visible = boxes.filter(b => !b.parentElement.hidden && !b.disabled);
    const check = visible.some(b => !b.checked);
    for (const item of visible) item.checked = check;
    update();
  });
  function update() {
    const query = search.value.trim().toLowerCase();
    let count = 0, newCount = 0, visible = 0, checked = 0;
    for (const item of boxes) {
      const label = item.parentElement;
      label.hidden = !label.textContent.toLowerCase().includes(query);
      if (!item.disabled && !label.hidden) {
        visible++;
        if (item.checked) checked++;
      }
      if (item.checked) {
        count++;
        if (!projects.includes(item.value) && !item.disabled) newCount++;
      }
    }
    status.textContent = !count ? "未限定目录：默认全开本机工作区与 GitHub 仓库"
      : (query && !visible ? "没有匹配的仓库，" : "") + "已限定 " + count + " 个项目" + (newCount ? "（保存时下载 " + newCount + " 个）" : "");
    all.hidden = !visible;
    all.textContent = (checked === visible ? "取消全选" : "全选") + (query ? "搜索结果" : "当前项目");
  }
  search.oninput = update;
  list.onchange = update;
  function add(name, repo) {
    let item = boxes.find(b => b.value === name);
    if (!item) {
      const label = el("label");
      item = el("input");
      item.type = "checkbox";
      item.value = name;
      item.checked = selected.includes(name);
      boxes.push(item);
      label.append(item, el("span"));
      list.append(label);
    }
    const local = projects.includes(name);
    item.disabled = !local && !repo;
    const title = item.nextElementSibling;
    title.textContent = repo?.full_name || name.replace("@", "/");
    if (repo) title.append(el("small", [repo.private ? "私有" : "公开",
      repo.archived ? "已归档" : repo.push ? "可推送" : "无推送权", local ? "已有副本" : "待下载"].join(" · ")));
    else if (!local) title.append(el("small", "副本已移走"));
  }
  for (const name of new Set([...selected, ...projects])) add(name);
  const load = button("从 GitHub 选择仓库", async () => {
    load.disabled = true;
    load.textContent = "正在读取 GitHub…";
    try {
      const rows = await api(repos);
      for (const row of rows) add(row.workspace, row);
      load.hidden = true;
      search.hidden = false;
      update();
      if (!rows.length) status.textContent += "，GitHub 没有返回仓库";
    } catch (error) {
      status.textContent = error.message;
      load.textContent = "重试读取 GitHub";
      load.disabled = false;
    }
  });
  inner.append(load, search, all, status, list);
  scope.append(el("small", "不选项目时，可读写本机协作工作区，并用本机 GitHub 账号克隆仓库、提 PR、推送或合并。直接发需求或用 /委派 开工，发 /任务 查进度。"), box);
  if (selected.length) box.open = true;
  update();
}

export async function prepareProjects(values, projects, submit) {
  if (!values.trusted || !values.workspace) return;
  const label = submit.textContent;
  try {
    for (const name of [values.workspace, ...values.extra_workspaces]) {
      if (projects.includes(name)) continue;
      submit.textContent = "正在下载 " + name.replace("@", "/").slice(0, 24);
      await api(repos + "/" + encodeURIComponent(name), { method: "POST" });
      projects.push(name);
    }
  } finally {
    submit.textContent = label;
  }
}

export function collaboration(host, saved, projects, group = false) {
  const hint = el("small");
  host.replaceChildren();
  function picker(container, title, initial, fallback) {
    const label = el("label", title), select = el("select");
    select.setAttribute("aria-label", title);
    select.append(new Option(fallback, ""));
    if (initial) select.add(new Option(initial, initial));
    select.value = initial || "";
    label.append(select);
    container.append(label);
    return select;
  }
  const selected = [saved.workspace, ...(saved.extra_workspaces || [])].filter(Boolean);
  const boxes = [];
  let role, worker, workerEffort;
  if (!group) {
    role = picker(host, "身份", "", "普通好友（只聊天）");
    role.add(new Option("可信协作者（可限定项目）", "trusted"));
    role.value = saved.trusted ? "trusted" : "";
    const scope = el("div", null, "collaboration");
    projectPicker(scope, selected, projects, boxes);
    host.append(scope);
    role.onchange = () => {
      scope.hidden = role.value !== "trusted";
    };
    role.onchange();
  }
  const modelBox = el("details"), modelBody = el("div", null, "collaboration");
  modelBox.append(el("summary", "自定义模型（默认跟随本机 Codex）"), modelBody);
  const chat = picker(modelBody, "聊天模型", saved.model, "跟随本机 Codex");
  const chatEffort = picker(modelBody, "聊天推理强度", saved.reasoning_effort, "跟随本机");
  if (!group) {
    worker = picker(modelBody, "派工模型", saved.worker_model, "跟随聊天模型");
    workerEffort = picker(modelBody, "派工推理强度", saved.worker_reasoning_effort, "跟随聊天");
  }
  modelBody.append(hint);
  host.append(modelBox);
  enhanceChoices(host);
  readCodexSettings().then(data => {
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
  }).catch(() => { hint.textContent = "模型列表暂未加载，已保留原设置。"; });
  return () => {
    const trusted = role?.value === "trusted";
    const names = trusted ? boxes.filter(b => b.checked).map(b => b.value) : [];
    const [workspace = "", ...extra_workspaces] = names;
    return {
      trusted, git_access: {}, deliverables: false,
      model: chat.value, reasoning_effort: chatEffort.value,
      worker_model: worker?.value || "", worker_reasoning_effort: workerEffort?.value || "",
      workspace, extra_workspaces,
    };
  };
}
