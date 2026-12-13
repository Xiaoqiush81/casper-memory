import { enhanceChoices } from "./choices.js?v=38";
import { $, api, toast, historyButton } from "./ui.js";
import { initChat } from "./chat.js?v=46";
import { initMemoryPanel } from "./memory_panel.js?v=42";
import { initNotifications } from "./notifications.js?v=2";
import { initProviderPanel } from "./provider_panel.js?v=43";
import { initTheme } from "./theme.js";
import { initPersonality } from "./personality.js";
import { importChatGPT } from "./zip_import.js?v=28";

const state = {
  projects: [],
  currentProjectId: "",
  attachments: [],
  currentId: null,
  manual: false,
  pending: false,
  currentTitle: "新对话",
  currentConversationProjectId: "",
};

const elements = {
  sidebar: $("#sidebar"),
  sidebarBackdrop: $("#sidebarBackdrop"),
  projectList: $("#projectList"),
  projectDialog: $("#projectDialog"),
  conversationProject: $("#conversationProject"),
  conversationList: $("#conversationList"),
  messages: $("#messages"),
  emptyState: $("#emptyState"),
  input: $("#messageInput"),
  send: $("#sendButton"),
  attach: $("#attachButton"),
  title: $("#chatTitle"),
  model: $("#modelLabel"),
  status: $("#runtimeStatus"),
  memoryIndicator: $("#memoryIndicator"),
  billingIndicator: $("#billingIndicator"),
  memoryDialog: $("#memoryDialog"),
  memoryList: $("#memoryList"),
  personalityDialog: $("#personalityDialog"),
  personalityEditor: $("#personalityEditor"),
  personalityPath: $("#personalityPath"),
  providerDialog: $("#providerDialog"),
  themeDialog: $("#themeDialog"),
};

const timeFormat = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });

async function refreshHealth() {
  try {
    const health = await api("/api/health");
    elements.model.textContent = `${health.provider} · ${health.model}`;
    elements.status.textContent = `${health.counts.conversations} 段对话 · ${health.counts.memories} 条记忆`;
    elements.memoryIndicator.textContent = `记忆 ${health.counts.memories}`;
    elements.status.classList.remove("offline");
  } catch (error) {
    if (error.status === 401) {
      elements.model.textContent = "待登录";
      elements.status.textContent = error.message;
      throw error;
    }
    elements.model.textContent = "本地运行时未连接";
    elements.status.textContent = "服务离线 · 请运行 start-background.ps1";
    elements.status.classList.add("offline");
    throw error;
  }
}

function openSidebar() {
  elements.sidebar.classList.add("open");
  $("#menuButton").setAttribute("aria-expanded", "true");
  elements.sidebarBackdrop.classList.add("open");
}

function closeSidebar() {
  elements.sidebar.classList.remove("open");
  $("#menuButton").setAttribute("aria-expanded", "false");
  elements.sidebarBackdrop.classList.remove("open");
}

function syncProjectSelect() {
  const select = elements.conversationProject;
  if (!select) return;
  const options = [
    Object.assign(document.createElement("option"), { value: "", textContent: "未归类" }),
    ...state.projects.map((p) => Object.assign(document.createElement("option"), { value: p.id, textContent: p.name })),
  ];
  select.replaceChildren(...options);
  select.value = state.currentConversationProjectId || "";
}

async function loadProjects() {
  state.projects = await api("/api/projects");
  $("#projectCount").textContent = state.projects.length;
  updateHistoryHeading();
  elements.projectList.replaceChildren();
  const makeFilter = (id, label, count = null, project = null) => {
    const row = document.createElement("div");
    row.className = `project-row${state.currentProjectId === id ? " active" : ""}`;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "project-item";
    const name = document.createElement("span");
    name.textContent = label;
    btn.append(name);
    if (count !== null) {
      const badge = document.createElement("small");
      badge.textContent = String(count);
      btn.append(badge);
    }
    btn.addEventListener("click", async () => {
      state.currentProjectId = id;
      $("#projects").open = false;
      $("#chatSearch").value = "";
      await Promise.all([loadProjects(), loadConversations(false)]);
    });
    row.append(btn);
    if (project) {
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "project-edit";
      edit.title = "编辑项目";
      edit.textContent = "•••";
      edit.addEventListener("click", (event) => {
        event.stopPropagation();
        openProjectDialog(project);
      });
      row.append(edit);
    }
    elements.projectList.append(row);
  };
  makeFilter("", "全部对话");
  makeFilter("__none__", "未归类");
  for (const project of state.projects) {
    makeFilter(project.id, project.name, project.conversation_count, project);
  }
  syncProjectSelect();
}

function openProjectDialog(project = null) {
  $("#projectId").value = project?.id || "";
  $("#projectName").value = project?.name || "";
  $("#projectHistoryOnly").checked = Boolean(project?.history_only);
  $("#projectInstructions").value = project?.instructions || "";
  $("#projectDialogTitle").textContent = project ? "编辑项目" : "新建项目";
  $("#deleteProjectButton").hidden = !project;
  elements.projectDialog.showModal();
  $("#projectName").focus();
}

async function saveProject(event) {
  event.preventDefault();
  const id = $("#projectId").value;
  const payload = {
    name: $("#projectName").value.trim(),
    history_only: $("#projectHistoryOnly").checked,
    instructions: $("#projectInstructions").value.trim(),
  };
  const saved = await api(id ? `/api/projects/${id}` : "/api/projects", {
    method: id ? "PATCH" : "POST",
    body: JSON.stringify(payload),
  });
  elements.projectDialog.close();
  if (!id) state.currentProjectId = saved.id;
  await Promise.all([loadProjects(), loadConversations(false)]);
  toast(id ? "项目已更新" : `已创建项目“${saved.name}”`);
}

async function deleteCurrentProject() {
  const id = $("#projectId").value;
  if (!id || !confirm("删除该项目？里面的对话不会被删除，会自动移回“未归类”。")) return;
  await api(`/api/projects/${id}`, { method: "DELETE" });
  if (state.currentProjectId === id) state.currentProjectId = "";
  if (state.currentConversationProjectId === id) state.currentConversationProjectId = "";
  elements.projectDialog.close();
  await Promise.all([loadProjects(), loadConversations(false)]);
  toast("项目已删除，对话已保留在未归类");
}

function updateHistoryHeading() {
  const project = state.projects.find(item => item.id === state.currentProjectId);
  const scope = project?.name || (state.currentProjectId === "__none__" ? "未归类" : "最近对话");
  $("#historyHeading").textContent = $("#chatSearch").value.trim() ? scope + " · 搜索结果" : scope;
}

let conversationRequest = 0;
async function loadConversations(selectFirst = false, before = null) {
  const request = ++conversationRequest;
  const search = $("#chatSearch").value.trim();
  const params = new URLSearchParams();
  if (before) params.set("before", before);
  if (search) params.set("search", search);
  if (state.currentProjectId) params.set("project_id", state.currentProjectId);
  const query = params.toString();
  const page = await api(`/api/conversations${query ? `?${query}` : ""}`);
  if (request !== conversationRequest) return;
  updateHistoryHeading();
  const list = elements.conversationList;
  if (before) list.querySelector(".history-more")?.remove();
  else list.replaceChildren();
  const fragment = document.createDocumentFragment();
  if (!before && !page.length) list.textContent = search ? "没有找到匹配的对话" : "暂无对话";
  for (const conversation of page) {
    const button = document.createElement("button");
    button.className = `conversation-item${conversation.id === state.currentId ? " active" : ""}`;
    button.dataset.id = conversation.id;
    const strong = document.createElement("strong");
    strong.textContent = conversation.title;
    button.title = `${conversation.message_count} 条 · ${timeFormat.format(conversation.updated_at * 1000)}`;
    button.append(strong);
    button.addEventListener("click", () => selectConversation(conversation).catch((error) => toast(error.message)));
    fragment.append(button);
  }
  if (page.length === 50) {
    fragment.append(historyButton("加载更早的对话", () =>
      loadConversations(false, page.at(-1).id)));
  }
  list.append(fragment);
  if (selectFirst && !state.currentId && page[0]) await selectConversation(page[0]);
}

async function selectConversation(conversation) {
  state.currentId = conversation.id;
  $("#crossRecall").checked = Boolean(conversation.cross_recall ?? true);
  $("#extractOlder").hidden = true;
  $("#extractStatus").textContent = "";
  state.currentTitle = conversation.title;
  state.currentConversationProjectId = conversation.project_id || "";
  elements.title.textContent = conversation.title;
  syncProjectSelect();
  closeSidebar();
  await reloadMessages(conversation.id);
  for (const button of elements.conversationList.querySelectorAll(".conversation-item")) {
    button.classList.toggle("active", button.dataset.id === state.currentId);
  }
}

async function createConversation() {
  $("#chatSearch").value = "";
  const projectId = state.currentProjectId && state.currentProjectId !== "__none__" ? state.currentProjectId : null;
  const conversation = await api("/api/conversations", {
    method: "POST",
    body: JSON.stringify({ title: "新对话", project_id: projectId }),
  });
  await Promise.all([loadProjects(), loadConversations(), refreshHealth()]);
  await selectConversation(conversation);
  elements.input.focus();
  closeSidebar();
}

async function renameConversation() {
  if (!state.currentId) return;
  const title = prompt("给这段对话换个名字", state.currentTitle)?.trim();
  if (!title || title === state.currentTitle) return;
  const conversation = await api(`/api/conversations/${state.currentId}`, {
    method: "PATCH",
    body: JSON.stringify({ title }),
  });
  state.currentTitle = conversation.title;
  elements.title.textContent = conversation.title;
  await loadConversations();
  toast("对话名称已更新");
}

async function mergeExport(file) {
  const button = $("#importButton");
  const label = button.querySelector("span");
  const input = $("#importFile");
  button.classList.add("busy");
  button.setAttribute("aria-busy", "true");
  input.disabled = true;
  label.textContent = "正在读取卷宗…";
  try {
    const totals = await importChatGPT(file, api, label);
    const duplicates = totals.duplicates ? `，跳过 ${totals.duplicates} 条重复消息` : "";
    toast(`导入 ${totals.conversations} 段新对话、${totals.messages} 条消息${duplicates}`);
    await Promise.all([loadProjects(), loadConversations(), refreshHealth()]);
    if (totals.messages && state.currentId && !elements.send.disabled) {
      await reloadMessages(state.currentId);
    }
  } finally {
    button.classList.remove("busy");
    button.removeAttribute("aria-busy");
    input.disabled = false;
    label.textContent = "增量导入 ChatGPT";
  }
}

const { loadBilling, openProvider } = initProviderPanel({ elements, closeSidebar, refreshHealth });
const { reviewCandidates } = initMemoryPanel({ state, elements, closeSidebar, refreshHealth, loadBilling });
const { reloadMessages, syncMessages } = initChat({
  state, elements, loadConversations, createConversation, loadBilling, reviewCandidates,
});
initPersonality({ elements, closeSidebar });
const { loadTheme } = initTheme({ elements, closeSidebar });

for (const id of ["#newChat", "#quickChat"]) {
  $(id).addEventListener("click", () => createConversation().catch(error => toast(error.message)));
}
$("#modelButton").addEventListener("click", () => openProvider().catch(error => toast(error.message)));
$("#settingsButton").addEventListener("click", () => $("#settingsSheet").showModal());
const checkIn = $("#checkIn");
const checkInHint = $("#checkInHint");
function showCheckIn({ chat, available }) {
  checkIn.checked = chat === state.currentId;
  checkIn.disabled = !available && !checkIn.checked;
  const move = chat && !checkIn.checked ? "开启将从另一对话移到这里。" : "";
  checkInHint.textContent = available
    ? move + "当天有安排且空闲 90 分钟后，9–21 点最多调用当前模型一次，消耗额度。手机弹窗需另开回复通知。"
    : "近期生活插件已关闭。";
}
checkIn.onchange = async () => {
  const id = state.currentId;
  checkIn.disabled = true;
  try {
    const result = await api("/api/push/proactive", {
      method: "PUT", body: JSON.stringify({ chat: checkIn.checked ? id : null }),
    });
    if (id === state.currentId) showCheckIn(result);
  } catch (error) {
    checkIn.checked = !checkIn.checked;
    checkIn.disabled = false;
    toast(error.message);
  }
};

$("#chatOptions").addEventListener("click", async () => {
  $("#recallOption").hidden = !state.currentId;
  $("#deleteConversation").hidden = !state.currentId;
  $("#chatSheet").showModal();
  const id = state.currentId;
  $("#checkInOption").hidden = !id;
  checkInHint.textContent = "";
  checkIn.disabled = true;
  checkIn.checked = false;
  if (!id) return;
  try {
    const result = await api("/api/push/proactive");
    if (id === state.currentId) showCheckIn(result);
  } catch (error) { checkInHint.textContent = error.message; }
});
$("#crossRecall").addEventListener("change", async ({ target }) => {
  const id = state.currentId;
  const enabled = target.checked;
  target.disabled = true;
  try {
    await api(`/api/conversations/${id}`, {
      method: "PATCH", body: JSON.stringify({ cross_recall: enabled }),
    });
    loadConversations().catch(error => toast(error.message));
  } catch (error) {
    if (state.currentId === id) target.checked = !enabled;
    toast(error.message);
  } finally {
    target.disabled = false;
  }
});
$("#deleteConversation").addEventListener("click", async () => {
  const id = state.currentId;
  if (!id || !confirm(`删除「${state.currentTitle}」？整段对话将从列表和检索中移除。原始数据、已存记忆和账单会保留。`)) return;
  try {
    await api(`/api/conversations/${id}`, { method: "DELETE" });
    if (state.currentId === id) await selectConversation({ id: null, title: "新对话" });
    await Promise.all([loadProjects(), loadConversations(false), refreshHealth()]);
    toast("对话已删除");
  } catch (error) {
    toast(error.message);
  }
});
for (const sheet of document.querySelectorAll(".action-sheet")) {
  sheet.addEventListener("click", event => {
    if (event.target === sheet || event.target.closest(".dialog-head button, .sheet-items button")) sheet.close();
  });
}
$("#chatSearch").addEventListener("input", event => {
  if (!event.isComposing) loadConversations().catch(error => toast(error.message));
});
$("#chatSearch").addEventListener("compositionend", () => loadConversations().catch(error => toast(error.message)));
$("#newProject").addEventListener("click", () => openProjectDialog());
$("#closeProject").addEventListener("click", () => elements.projectDialog.close());
$("#projectForm").addEventListener("submit", (event) => saveProject(event).catch((error) => toast(error.message)));
$("#deleteProjectButton").addEventListener("click", () => deleteCurrentProject().catch((error) => toast(error.message)));
elements.conversationProject.addEventListener("change", async () => {
  if (!state.currentId) return;
  const projectId = elements.conversationProject.value || null;
  try {
    await api(`/api/conversations/${state.currentId}`, {
      method: "PATCH",
      body: JSON.stringify({ project_id: projectId }),
    });
    $("#chatSheet").close();
    state.currentConversationProjectId = projectId || "";
    await Promise.all([loadProjects(), loadConversations(false)]);
    toast("已更新对话所属项目");
  } catch (error) {
    toast(error.message);
  }
});
$("#renameConversation").addEventListener("click", () => renameConversation().catch((error) => toast(error.message)));
$("#menuButton").addEventListener("click", openSidebar);
$("#closeSidebar").addEventListener("click", closeSidebar);
elements.sidebarBackdrop.addEventListener("click", closeSidebar);
$("#importFile").addEventListener("change", (event) => {
  const [file] = event.target.files;
  if (file) mergeExport(file).catch((error) => toast(error.message));
  event.target.value = "";
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("dialog[open]")) closeSidebar();
});

async function openNotificationChat(id) {
  if (id === state.currentId && elements.send.disabled) return closeSidebar();
  const conversation = await api("/api/conversations/" + encodeURIComponent(id));
  await selectConversation(conversation);
}

enhanceChoices(document);
function syncChats(id) {
  if (document.hidden) return;
  loadConversations().catch(error => toast(error.message));
  if (state.currentId && (!id || id === state.currentId)) {
    syncMessages(state.currentId).catch(error => toast(error.message));
  }
}
document.addEventListener("visibilitychange", () => syncChats());
window.addEventListener("online", () => syncChats());
initNotifications({ $, api, toast, openNotificationChat, syncChats });
const linkedChat = new URLSearchParams(location.search).get("chat");
loadBilling().catch(error => toast(error.message));
Promise.all([loadTheme(), loadProjects(), refreshHealth(), loadConversations(!linkedChat)])
  .then(async () => {
    if (linkedChat) {
      history.replaceState(null, "", location.pathname);
      await openNotificationChat(linkedChat);
    }
  }).catch(error => toast(error.message));
