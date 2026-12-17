import { initPluginPanel } from "./plugin_panel.js?v=143";
import { enhanceChoices } from "./choices.js?v=77";
import { bindFeedback, bindOrb, bindRipples, enterPage } from "./motion.js?v=95";
import { initLibrary } from "./library.js?v=143";
import { $, api, toast, busyAction } from "./ui.js";
import { initChat } from "./chat.js?v=133";
import { initMemoryPanel } from "./memory_panel.js?v=79";
import { initNotifications } from "./notifications.js?v=122";
import { initProviderPanel } from "./provider_panel.js?v=125";
import { initTheme } from "./theme.js?v=82";
import { initPersonality } from "./personality.js?v=79";
import { importChatGPT } from "./zip_import.js?v=28";

const state = {
  projects: [],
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

const library = initLibrary({ state, selectConversation, createConversation, openProjectDialog, closeSidebar, openSidebar });
const loadConversations = library.loadRecent;

async function refreshHealth() {
  try {
    const health = await api("/api/health");
    state.maxFiles = health.max_files ?? 4;
    $("#openChannels").dataset.qq = String(health.qq_installed !== false);
    $("#activityGroups").hidden = health.qq_installed === false;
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
    elements.status.textContent = error.status === 525 ? "远程连接暂时失败" : "暂时无法连接小家";
    elements.status.classList.add("offline");
    throw error;
  }
}

function openSidebar() {
  if (!matchMedia("(max-width: 760px)").matches) return;
  elements.sidebar.inert = false;
  $(".chat-panel").inert = true;
  elements.sidebar.classList.add("open");
  $("#openSearch").focus();
  $("#menuButton").setAttribute("aria-expanded", "true");
  elements.sidebarBackdrop.classList.add("open");
}

function closeSidebar() {
  const mobile = matchMedia("(max-width: 760px)").matches;
  const restoreFocus = mobile && elements.sidebar.contains(document.activeElement);
  $(".chat-panel").inert = false;
  elements.sidebar.inert = mobile;
  elements.sidebar.classList.remove("open");
  $("#menuButton").setAttribute("aria-expanded", "false");
  elements.sidebarBackdrop.classList.remove("open");
  if (restoreFocus) $("#menuButton").focus({ preventScroll: true });
}

function syncProjectSelect() {
  $("#parentProject").hidden = !state.currentConversationProjectId;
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
  library.refresh();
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
  await loadProjects();
  if (!id) library.openProject(saved.id);
  toast(id ? "项目已更新" : `已创建项目“${saved.name}”`);
}

async function deleteCurrentProject() {
  const id = $("#projectId").value;
  if (!id || !confirm("删除该项目？里面的对话不会被删除，会自动移回“未归类”。")) return;
  await api(`/api/projects/${id}`, { method: "DELETE" });
  if (state.currentConversationProjectId === id) state.currentConversationProjectId = "";
  elements.projectDialog.close();
  await Promise.all([loadProjects(), loadConversations(false)]);
  toast("项目已删除，对话已保留在未归类");
}

async function selectConversation(conversation, page, request = Symbol()) {
  state.navigation = request;
  $("#retryNotification").hidden = true;
  library.close();
  state.currentId = conversation.id;
  $("#crossRecall").checked = Boolean(conversation.cross_recall ?? true);
  $("#extractOlder").hidden = true;
  $("#extractStatus").textContent = "";
  state.currentTitle = conversation.title;
  state.currentConversationProjectId = conversation.project_id || "";
  elements.title.textContent = conversation.title;
  syncProjectSelect();
  closeSidebar();
  await reloadMessages(conversation.id, page);
  if (state.currentId === conversation.id) enterPage(elements.messages);
  for (const button of elements.conversationList.querySelectorAll(".conversation-item")) {
    button.classList.toggle("active", button.dataset.id === state.currentId);
  }
}

async function createConversation(projectId = null) {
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
bindFeedback();
initPluginPanel(state);
$("#openConsole").onclick = $("#openChannels").onclick = async event => {
  const logs = event.currentTarget.id === "openConsole";
  try { (await import("./channel_panel.js?v=146")).openChannels(logs); }
  catch (error) { toast(error.message); }
};
bindOrb($(".orb"), elements.input);
bindRipples($(".theme-preview"));
const { loadTheme } = initTheme({ elements, closeSidebar });

for (const id of ["#newChat", "#quickChat"]) {
  $(id).addEventListener("click", () => busyAction($(id), () => createConversation(id === "#quickChat" ? state.currentConversationProjectId || null : null)).catch(error => toast(error.message)));
}
$("#modelButton").addEventListener("click", () => openProvider().catch(error => toast(error.message)));
$("#settingsButton").addEventListener("click", () => $("#settingsSheet").showModal());
const checkIn = $("#checkIn");
const checkInHint = $("#checkInHint");
const defaultHint = checkInHint.textContent;
function showCheckIn({ chat, available }) {
  checkIn.checked = chat === state.currentId;
  checkIn.disabled = !available && !checkIn.checked;
  const move = chat && !checkIn.checked ? "开启将从另一对话移到这里。" : "";
  checkInHint.textContent = available
    ? move + defaultHint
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
    checkInHint.textContent = error.message;
  }
};

const handoff = $("#handoff");
const dailyChat = $("#dailyChat");
function renderHandoff({options, selected, snapshot, daily, can_daily}) {
  $("#dailyOption").hidden = $("#dailyHint").hidden = !can_daily;
  dailyChat.checked = daily;
  const items = [new Option("不接续", "")];
  for (const row of options) {
    const name = row.label || row.title;
    if (!row.anchor) {
      const empty = new Option(name + " · 暂无记录，先私聊机器人", "");
      empty.disabled = true;
      items.push(empty);
      continue;
    }
    const current = row.id === selected;
    const newer = current && snapshot && snapshot !== row.anchor;
    if (newer) items.push(new Option(name + " · 上次选的位置", snapshot, false, true));
    items.push(new Option(newer ? name + " · 接到最新" : name, row.anchor, false, current && !newer));
  }
  handoff.replaceChildren(...items);
  $("#handoffOption").hidden = $("#handoffHint").hidden = !options.length;
}
async function loadHandoff(id) {
  try {
    const data = await api(`/api/conversations/${id}/handoff`);
    if (id === state.currentId) renderHandoff(data);
  } catch (error) { if (id === state.currentId) toast(error.message); }
}
dailyChat.addEventListener("change", async () => {
  const id = state.currentId;
  dailyChat.disabled = true;
  try {
    const data = await api('/api/conversations/' + id + '/handoff?daily=' + dailyChat.checked, {method:"PUT"});
    if (id === state.currentId) renderHandoff(data);
    await loadConversations();
  } catch (error) {
    toast(error.message);
    if (id === state.currentId) await loadHandoff(id);
  } finally { dailyChat.disabled = false; }
});
handoff.addEventListener("change", async () => {
  const id = state.currentId;
  const anchor = handoff.value;
  handoff.disabled = true;
  try {
    const data = await api(`/api/conversations/${id}/handoff?anchor=${encodeURIComponent(anchor)}`, {method:"PUT"});
    if (id !== state.currentId) return;
    renderHandoff(data);
    toast(anchor ? "下一次回复会接着聊" : "已停止接续");
  } catch (error) {
    toast(error.message);
    if (id === state.currentId) await loadHandoff(id);
  } finally { handoff.disabled = false; }
});

$("#chatOptions").addEventListener("click", async () => {
  $("#dailyOption").hidden = $("#dailyHint").hidden = true;
  $("#handoffOption").hidden = $("#handoffHint").hidden = true;
  if (state.currentId) loadHandoff(state.currentId);
  $("#recallOption").hidden = !state.currentId;
  $("#deleteConversation").hidden = !state.currentId;
  $("#chatSheet").showModal();
  const id = state.currentId;
  $("#checkInOption").hidden = !id;
  checkInHint.hidden = !id;
  checkInHint.textContent = defaultHint;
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
    if (event.target === sheet || event.target.closest(".dialog-head button, .sheet-items > button")) sheet.close();
  });
}
$("#closeProject").addEventListener("click", () => elements.projectDialog.close());
$("#projectForm").addEventListener("submit", event => {
  event.preventDefault();
  busyAction(event.submitter || $("#projectForm button[type=submit]"), () => saveProject(event)).catch(error => toast(error.message));
});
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
matchMedia("(max-width: 760px)").addEventListener("change", closeSidebar);
closeSidebar();
for (const button of document.querySelectorAll("[data-open]")) {
  button.onclick = () => document.getElementById(button.dataset.open).click();
}
elements.sidebarBackdrop.addEventListener("click", closeSidebar);

// Leave vertical scrolling and pinch gestures to the browser.
let swipeStart;
elements.sidebar.addEventListener("touchstart", event => {
  swipeStart = event.touches.length === 1 && elements.sidebar.classList.contains("open")
    ? event.touches[0] : null;
}, { passive: true });
elements.sidebar.addEventListener("touchend", event => {
  if (!swipeStart) return;
  const end = event.changedTouches[0];
  const left = swipeStart.clientX - end.clientX;
  if (left > 56 && left > 1.5 * Math.abs(end.clientY - swipeStart.clientY)) closeSidebar();
  swipeStart = null;
}, { passive: true });
$("#importFile").addEventListener("change", (event) => {
  const [file] = event.target.files;
  if (file) mergeExport(file).catch((error) => toast(error.message));
  event.target.value = "";
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Tab" && elements.sidebar.classList.contains("open") && !$("dialog[open]")) {
    const controls = [...elements.sidebar.querySelectorAll("button:not(:disabled), a[href], input:not(:disabled)")]
      .filter(el => el.getClientRects().length);
    const next = event.shiftKey ? controls.at(-1) : controls[0];
    const edge = event.shiftKey ? controls[0] : controls.at(-1);
    if (document.activeElement === edge || !elements.sidebar.contains(document.activeElement)) {
      event.preventDefault();
      next?.focus();
    }
  }
  if (event.key === "Escape" && !$("dialog[open]")) {
    if (elements.sidebar.classList.contains("open")) closeSidebar();
    else library.back();
  }
});

async function openNotificationChat(id) {
  const request = state.navigation = Symbol();
  const retry = $("#retryNotification");
  retry.hidden = true;
  const path = "/api/conversations/" + encodeURIComponent(id);
  try {
    // A push follows persistence. Read the committed page even if a suspended
    // stream still owns the send button. Leave the current chat intact on failure.
    const [conversation, page] = await Promise.all([api(path), api(path + "/messages")]);
    if (request !== state.navigation) return;
    for (const sheet of document.querySelectorAll(".action-sheet[open]")) sheet.close();
    await selectConversation(conversation, page, request);
    if (request !== state.navigation) return;
    const url = new URL(location.href);
    if (url.searchParams.has("chat")) {
      url.searchParams.delete("chat");
      history.replaceState(history.state, "", url);
    }
  } catch (error) {
    if (state.navigation !== request) return;
    retry.hidden = false;
    retry.onclick = () => openNotificationChat(id);
    toast(error.message);
  }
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
// Decoration failures must not interrupt chat startup or notification navigation.
import("./effects.js?v=128").then(module => module.initEffects()).catch(error => {
  console.warn("装饰效果不可用", error);
  $("#effectHint").textContent = "效果组件未载入，暂用静态背景。";
  document.querySelectorAll(".environment input").forEach(input => input.disabled = true);
});

const linkedChat = new URLSearchParams(location.search).get("chat");
loadBilling().catch(error => toast(error.message));
loadTheme().catch(error => toast(error.message));
if (linkedChat) openNotificationChat(linkedChat);
for (const task of [loadProjects(), refreshHealth(), loadConversations(!linkedChat)]) {
  task.catch(error => toast(error.message));
}
