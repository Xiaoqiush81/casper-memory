import { initNotifications } from "./notifications.js?v=1";
import { initProviderPanel } from "./provider_panel.js?v=31";
import { initThemeAndPersonality } from "./theme_personality.js?v=22";
import { importChatGPT } from "./zip_import.js?v=28";

const fragment = new URLSearchParams(window.location.hash.slice(1));
const bootToken = fragment.get("app_token");
if (bootToken) {
  localStorage.setItem("casper-app-token", bootToken);
  history.replaceState(null, "", `${location.pathname}${location.search}`);
}

const state = {
  projects: [],
  currentProjectId: "",
  conversations: [],
  attachments: [],
  currentId: null,
  manual: false,
  pending: false,
  currentTitle: "新对话",
  currentConversationProjectId: "",
  usedMemories: [],
  token: bootToken || localStorage.getItem("casper-app-token") || "",
};

const $ = (selector) => document.querySelector(selector);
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
  toast: $("#toast"),
};

async function api(path, options = {}) {
  const { responseType, ...requestOptions } = options;
  const headers = { ...(options.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  if (options.body && !(options.body instanceof FormData)) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { ...requestOptions, headers });
  if (response.status === 401) {
    const token = prompt("请输入 Casper 小家的应用令牌");
    if (token) {
      state.token = token;
      localStorage.setItem("casper-app-token", token);
      return api(path, options);
    }
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(detail.detail || `请求失败：${response.status}`);
  }
  return responseType === "blob" ? response.blob() : response.json();
}

function toast(message) {
  elements.toast.textContent = message;
  elements.toast.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => elements.toast.classList.remove("show"), 2600);
}

function formatTime(timestamp) {
  return new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(new Date(timestamp * 1000));
}

async function refreshHealth() {
  try {
    const health = await api("/api/health");
    elements.model.textContent = `${health.provider} · ${health.model}`;
    elements.status.textContent = `${health.counts.conversations} 段对话 · ${health.counts.memories} 条记忆`;
    elements.memoryIndicator.textContent = `记忆 ${health.counts.memories}`;
    elements.status.classList.remove("offline");
    await loadBilling();
  } catch (error) {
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
  state.conversations = before ? [...state.conversations, ...page] : page;
  elements.conversationList.replaceChildren();
  if (!state.conversations.length) elements.conversationList.textContent = search ? "没有找到匹配的对话" : "暂无对话";
  for (const conversation of state.conversations) {
    const button = document.createElement("button");
    button.className = `conversation-item${conversation.id === state.currentId ? " active" : ""}`;
    button.dataset.id = conversation.id;
    const strong = document.createElement("strong");
    strong.textContent = conversation.title;
    button.title = `${conversation.message_count} 条 · ${formatTime(conversation.updated_at)}`;
    button.append(strong);
    button.addEventListener("click", () => selectConversation(conversation).catch((error) => toast(error.message)));
    elements.conversationList.append(button);
  }
  if (page.length === 50) {
    elements.conversationList.append(historyButton("加载更早的对话", () =>
      loadConversations(false, page.at(-1).id)));
  }
  if (selectFirst && !state.currentId && state.conversations[0]) await selectConversation(state.conversations[0]);
}

function historyButton(label, load) {
  const button = document.createElement("button");
  button.className = "ghost history-more";
  button.textContent = label;
  button.addEventListener("click", async () => {
    button.disabled = true;
    try { await load(button); }
    catch (error) { toast(error.message); }
    finally { button.disabled = false; }
  });
  return button;
}

function formatUsage(usage) {
  if (!usage || (!usage.input_tokens && !usage.output_tokens)) return "";
  const input = Number(usage.input_tokens || 0);
  const output = Number(usage.output_tokens || 0);
  const cached = Number(usage.cached_input_tokens || 0);
  const cacheNote = cached > 0 && input > 0
    ? `（缓存命中 ${cached.toLocaleString()} · ${Math.round((cached / input) * 100)}%）`
    : "";
  const cost = usage.estimated_cost == null ? "费用未知" : `${usage.currency} ${usage.estimated_cost.toFixed(6)}`;
  return `${cost} · Token：输入 ${input.toLocaleString()}${cacheNote} · 输出 ${output.toLocaleString()}`;
}

function syncReplyMode() {
  const manual = state.manual || state.pending;
  $("#manualMode").textContent = manual ? "手动回复" : "即时回复";
  $("#manualMode").setAttribute("aria-pressed", String(manual));
  $("#generateNow").hidden = !state.pending;
  elements.input.placeholder = manual ? "可以连发，最后点开始生成" : "给爸爸发信息……";
  elements.send.setAttribute("aria-label", manual ? "发送并等待" : "发送");
}

$("#manualMode").addEventListener("click", () => {
  if (state.pending) return toast("先生成或删除待回复的消息，再切回即时回复");
  state.manual = !state.manual;
  localStorage.setItem("casper-manual", String(state.manual));
  syncReplyMode();
});
state.manual = localStorage.getItem("casper-manual") === "true";
syncReplyMode();

const editor = $("#messageEditor");
function messageActions(article, message) {
  article.dataset.message = message.id;
  if (message.delivery === "pending") article.dataset.pending = "";
  const label = article.querySelector(".message-label");
  if (message.delivery === "pending") {
    const badge = document.createElement("span");
    badge.className = "pending-label";
    badge.textContent = "· 待回复";
    label.append(badge);
  }
  if (message.metadata?.edited) label.classList.add("edited");
  const button = document.createElement("button");
  button.className = "message-action";
  button.textContent = "•••";
  button.ariaLabel = "消息操作";
  button.addEventListener("click", () => {
    const imported = message.external_id != null;
    editor.dataset.message = message.id;
    $("#editText").value = article.querySelector(".bubble").textContent;
    $("#editText").readOnly = imported;
    $("#saveMessage").hidden = imported;
    $("#editNote").textContent = imported ? "导入原文只读。删除仅从小家的对话与检索中隐藏。" :
      "只修改这一条，保留附件和后续回复。已提炼的记忆需另行管理。";
    editor.showModal();
  });
  label.append(button);
}

async function updateMessage(remove) {
  const chat = state.currentId;
  const text = $("#editText").value.trim();
  if (remove && !confirm("从聊天和检索中删除这条消息？原始数据、已保存记忆和计费记录会保留。")) return;
  if (!remove && !text) return;
  try {
    await api(`/api/conversations/${chat}/messages/${editor.dataset.message}`,
      remove ? {method: "DELETE"} : {method: "PATCH", body: JSON.stringify({message: text})});
    editor.close();
    if (state.currentId !== chat) return;
    const article = elements.messages.querySelector(`[data-message="${CSS.escape(editor.dataset.message)}"]`);
    if (remove) {
      releasePreviews(article);
      article.remove();
      if (!elements.messages.querySelector(".message")) await reloadMessages(chat);
    } else {
      article.querySelector(".bubble").textContent = text;
      article.querySelector(".message-label").classList.add("edited");
    }
    state.pending = !!elements.messages.querySelector("[data-pending]");
    syncReplyMode();
    await loadConversations();
  } catch (error) {
    $("#editNote").textContent = error.message;
  }
}
$("#cancelEdit").onclick = () => editor.close();
$("#removeMessage").onclick = () => updateMessage(true);
$("#editMessageForm").onsubmit = event => { event.preventDefault(); updateMessage(false); };

function addMessage(role, content, memories = [], model = "", target = elements.messages, attachments = [], usage = null, stats = null) {
  elements.emptyState.hidden = true;
  const article = document.createElement("article");
  article.className = `message ${role}`;
  const label = document.createElement("div");
  label.className = "message-label";
  label.textContent = role === "user" ? "小猪" : `Casper${model ? ` · ${model}` : ""}`;
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.textContent = content;
  article.append(label, bubble);
  for (const item of attachments) {
    if (!item || typeof item !== "object") continue;
    const isLocal = typeof item.id === "string" && /^[a-f0-9]{64}$/.test(item.id) && typeof item.media_type === "string";
    if (!isLocal) {
      const chip = document.createElement("div");
      chip.className = "used-memory";
      chip.textContent = `原包附件：${item.name || item.id || "文件"}`;
      article.append(chip);
      continue;
    }
    if (item.media_type.startsWith("image/")) article.append(attachmentPreview(item));
    const row = document.createElement("div");
    row.className = "message-actions";
    const button = historyButton(`重新附带：${item.name}`, async () => {
      if (state.attachments.length >= 4) throw new Error("每轮最多 4 个附件");
      if (!state.attachments.some((value) => value.id === item.id)) state.attachments.push(item);
      renderAttachments();
    });
    row.append(button);
    row.append(historyButton("下载原件", async () => {
      const blob = await api(`/api/attachments/${item.id}`, { responseType: "blob" });
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = item.name;
      link.click();
      URL.revokeObjectURL(link.href);
    }));
    article.append(row);
  }
  if (memories.length) {
    const used = document.createElement("div");
    used.className = "used-memory";
    const source = stats?.semantic_recall ? "本轮参考（含语义召回）" : "本轮参考";
    used.textContent = `${source}：${memories.map((item) => item.title).join("、")}`;
    article.append(used);
  }
  if (stats?.summary_count || stats?.cross_window_count || stats?.lookup_sources) {
    const recall = document.createElement("div");
    recall.className = "used-memory";
    const parts = [];
    if (stats.summary_count) parts.push(`本窗早期 ${stats.summary_count} 段`);
    if (stats.cross_window_count) parts.push(`跨窗 ${stats.cross_window_count} 段`);
    if (stats.lookup_sources) parts.push(`主动补查 ${stats.lookup_sources.length} 段`);
    recall.textContent = parts.join(" · ");
    article.append(recall);
  }
  const usageText = formatUsage(usage);
  if (usageText) {
    const badge = document.createElement("div");
    badge.className = "used-memory";
    badge.textContent = usageText;
    if (stats?.estimated_text_tokens != null) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = usageText;
      const over = stats.estimated_text_tokens > stats.text_token_budget ? "（保留当前问题，已超目标）" : "";
      details.append(summary, `基础文本约 ${stats.estimated_text_tokens} / ${stats.text_token_budget} Token${over} · 系统含核心记忆 ${stats.system_tokens} · 对话含本轮 ${stats.history_tokens} · 参考资料 ${stats.reference_tokens} · 早期摘录 ${stats.summary_count || 0} 条 · 裁去旧消息 ${stats.history_messages_omitted} 条。估算不含图片、补查和监工追加内容。用量来自 ${usage.requests} 次模型回报。`);
      badge.replaceChildren(details);
    }
    article.append(badge);
  }
  target.append(article);
  if (target === elements.messages) elements.messages.scrollTop = elements.messages.scrollHeight;
  return article;
}

async function selectConversation(conversation) {
  state.currentId = conversation.id;
  state.pending = false;
  syncReplyMode();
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

async function reloadMessages(conversationId) {
  releasePreviews(elements.messages);
  elements.messages.replaceChildren(elements.emptyState);
  elements.emptyState.hidden = false;
  await loadMessagePage(conversationId);
}

async function loadMessagePage(conversationId, before = null, previousButton = null) {
  const messages = await api(`/api/conversations/${conversationId}/messages${before ? `?before=${encodeURIComponent(before)}` : ""}`);
  if (state.currentId !== conversationId) return;
  const oldHeight = elements.messages.scrollHeight;
  const oldTop = elements.messages.scrollTop;
  previousButton?.remove();
  const fragment = document.createDocumentFragment();
  if (messages.length === 50) {
    fragment.append(historyButton("加载更早的消息", (button) =>
      loadMessagePage(conversationId, messages[0].id, button)));
  }
  if (!before) {
    state.pending = messages.some(message => message.delivery === "pending");
    syncReplyMode();
  }
  for (const message of messages) {
    const article = addMessage(
      message.role,
      message.content,
      [],
      message.metadata?.model || "",
      fragment,
      message.metadata?.attachments || [],
      message.metadata?.usage || null, message.metadata?.context_stats,
    );
    messageActions(article, message);
  }
  elements.messages.prepend(fragment);
  elements.messages.scrollTop = before
    ? oldTop + elements.messages.scrollHeight - oldHeight
    : elements.messages.scrollHeight;
}

async function createConversation() {
  $("#chatSearch").value = "";
  const projectId = state.currentProjectId && state.currentProjectId !== "__none__" ? state.currentProjectId : null;
  const conversation = await api("/api/conversations", {
    method: "POST",
    body: JSON.stringify({ title: "新对话", project_id: projectId }),
  });
  await Promise.all([loadProjects(), loadConversations(), refreshHealth()]);
  await selectConversation({ ...conversation, message_count: 0 });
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

async function sendMessage(event, generate = false) {
  event.preventDefault();
  if (elements.send.disabled) return;
  const message = elements.input.value.trim();
  if (!generate && !message) return;
  if (generate && (message || state.attachments.length)) return toast("请先发送输入框里的内容，再开始生成");
  if (!state.currentId) await createConversation();
  const conversationId = state.currentId;
  const queue = !generate && (state.manual || state.pending);
  const attachments = [...state.attachments];
  let outgoing;
  if (!generate) {
    state.attachments = [];
    renderAttachments();
    elements.input.value = "";
    resizeInput();
    outgoing = addMessage("user", message, [], "", elements.messages, attachments);
  }
  elements.send.disabled = true;
  elements.send.ariaBusy = "true";
  elements.attach.disabled = true;
  try {
    const result = generate
      ? await api(`/api/conversations/${conversationId}/generate`, {method: "POST"})
      : await api(queue ? "/api/chat/pending" : "/api/chat", {
          method: "POST",
          body: JSON.stringify({conversation_id: conversationId, message, attachment_ids: attachments.map(item => item.id)}),
        });
    if (queue) {
      if (state.currentId === conversationId) {
        messageActions(outgoing, {id: result.id, delivery: "pending"});
        state.pending = true;
        syncReplyMode();
      }
      return;
    }
    if (state.currentId === conversationId) {
      if (generate) {
        for (const article of elements.messages.querySelectorAll("[data-pending]")) {
          delete article.dataset.pending;
          article.querySelector(".pending-label").remove();
        }
        state.pending = false;
        syncReplyMode();
      } else {
        messageActions(outgoing, {id: result.user_message_id});
      }
      state.usedMemories = result.memories;
      elements.model.textContent = `${result.provider} · ${result.model}`;
      const reply = addMessage("assistant", result.message.content, result.memories, result.model,
                               elements.messages, [], result.usage || null, result.context_stats);
      messageActions(reply, result.message);
    }
    await Promise.all([loadConversations(), refreshHealth()]);
    if (result.context_stats && state.currentId === conversationId) {
      const stats = result.context_stats;
      const cross = stats.cross_window_count ? `、跨窗 ${stats.cross_window_count} 段` : "";
      toast(`本轮：历史 ${stats.history_chars_sent} 字、核心记忆 ${stats.core_memory_chars_sent || 0} 字、动态记忆 ${stats.memory_chars_sent || 0} 字${cross}`);
    }
  } catch (error) {
    toast(error.message);
    if (state.currentId === conversationId) {
      if (queue) {
        releasePreviews(outgoing);
        outgoing.remove();
        elements.input.value = [message, elements.input.value].filter(Boolean).join("\n");
        state.attachments = attachments;
        renderAttachments();
        resizeInput();
      } else addMessage("assistant", `运行时出错：${error.message}`);
    }
  } finally {
    elements.send.disabled = false;
    elements.send.ariaBusy = "false";
    elements.attach.disabled = false;
    if (state.currentId === conversationId) elements.input.focus();
  }
}

function resizeInput() {
  elements.input.style.height = "auto";
  elements.input.style.height = `${Math.min(elements.input.scrollHeight, 180)}px`;
}

function renderAttachments() {
  releasePreviews($("#pendingAttachments"));
  $("#pendingAttachments").replaceChildren(...state.attachments.map((item) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "ghost";
    button.textContent = `${item.name} ×`;
    if (item.media_type.startsWith("image/")) button.prepend(attachmentPreview(item));
    button.title = "移除本轮附件（保留本地原件）";
    button.addEventListener("click", () => {
      state.attachments = state.attachments.filter((value) => value.id !== item.id);
      renderAttachments();
    });
    return button;
  }));
}

// Fetch authenticated images only near the viewport, not the entire archive.
// The decoded image remains visible after releasing its temporary blob URL.
const previewObserver = new IntersectionObserver((entries) => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    const img = entry.target;
    previewObserver.unobserve(img);
    api(`/api/attachments/${img.dataset.attachmentId}`, { responseType: "blob" }).then((blob) => {
      if (!img.isConnected) return;
      const url = URL.createObjectURL(blob);
      img.onload = img.onerror = () => URL.revokeObjectURL(url);
      img.src = url;
    }).catch(() => { img.alt = `图片加载失败：${img.alt}（可下载原件）`; });
  }
}, { rootMargin: "200px" });

function attachmentPreview(item) {
  const img = document.createElement("img");
  img.className = "attachment-preview";
  img.alt = item.name;
  img.dataset.attachmentId = item.id;
  img.decoding = "async";
  previewObserver.observe(img);
  return img;
}

function releasePreviews(container) {
  container.querySelectorAll(".attachment-preview").forEach((img) => previewObserver.unobserve(img));
}

$("#attachButton").addEventListener("click", () => $("#attachmentInput").click());
$("#attachmentInput").addEventListener("change", async (event) => {
  const button = $("#attachButton");
  button.disabled = true;
  elements.send.disabled = true;
  try {
    for (const file of event.target.files) {
      if (state.attachments.length >= 4) throw new Error("每轮最多 4 个附件");
      const form = new FormData();
      form.append("file", file);
      const item = await api("/api/attachments", { method: "POST", body: form });
      if (!state.attachments.some((value) => value.id === item.id)) state.attachments.push(item);
      renderAttachments();
      if (item.reused) toast("已复用本地附件，不重复保存");
    }
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; elements.send.disabled = false; event.target.value = ""; }
});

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

async function extractMemories(before = "") {
  const id = state.currentId;
  const status = $("#extractStatus");
  const recent = $("#extractRecent");
  const older = $("#extractOlder");
  if (!id) {
    status.textContent = "请先打开一段对话。";
    return;
  }
  if (!confirm(`将《${state.currentTitle}》的${before ? "更早" : "最近"}一批用户原话交给当前模型提炼？`)) return;
  recent.disabled = older.disabled = true;
  status.textContent = "正在提炼…";
  try {
    const query = before ? "?before=" + encodeURIComponent(before) : "";
    const result = await api(`/api/conversations/${id}/extract${query}`, {method: "POST"});
    if (id !== state.currentId) return;
    older.hidden = !result.before;
    older.dataset.before = result.before || "";
    status.textContent = `读取 ${result.read} 条，新增 ${result.created} 条候选。审核后才会启用。`;
    $("#memoryFilter").value = "candidate";
    await loadMemories();
  } catch (error) {
    if (id === state.currentId) status.textContent = error.message;
  } finally {
    recent.disabled = older.disabled = false;
    await loadBilling();
  }
}

async function loadMemories() {
  const filter = $("#memoryFilter").value;
  const memories = await api(`/api/memories${filter ? `?status=${encodeURIComponent(filter)}` : ""}`);
  elements.memoryList.replaceChildren();
  if (!memories.length) {
    const empty = document.createElement("p");
    empty.textContent = "目前没有记忆。先手工放一条，或从当前对话提炼。";
    empty.style.color = "var(--muted)";
    elements.memoryList.append(empty);
    return;
  }
  for (const memory of memories) {
    const card = document.createElement("article");
    card.className = "memory-card";
    const header = document.createElement("header");
    const title = document.createElement("strong");
    title.textContent = memory.title;
    const status = document.createElement("span");
    status.className = "memory-status";
    const baseStatus = { active: "已启用", candidate: "候选", archived: "已删除", rejected: "已拒绝" }[memory.status] || memory.status;
    status.textContent = memory.status === "active" && Number(memory.importance) >= 5 ? `${baseStatus} · 核心常驻` : `${baseStatus} · ★${memory.importance ?? 3}`;
    const body = document.createElement("p");
    body.textContent = memory.content;
    header.append(title, status);
    card.append(header, body);
    if (memory.sources?.length) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = "查看原文节选";
      details.append(summary);
      for (const text of memory.sources) {
        const excerpt = document.createElement("p");
        excerpt.textContent = text;
        details.append(excerpt);
      }
      card.append(details);
    }
    const actions = document.createElement("div");
    actions.className = "memory-card-actions";
    if (memory.status === "candidate") {
      const activate = document.createElement("button");
      activate.className = "ghost";
      activate.textContent = "审核并启用";
      activate.addEventListener("click", async () => {
        await api(`/api/memories/${memory.id}`, {
          method: "PATCH",
          body: JSON.stringify({ status: "active", reason: "approved in memory manager" }),
        });
        await loadMemories();
        await refreshHealth();
      });
      actions.append(activate);
    }
    const edit = document.createElement("button");
    edit.className = "ghost"; edit.textContent = "编辑";
    edit.addEventListener("click", () => editMemory(memory));
    actions.append(edit);
    if (memory.status !== "archived") {
      const remove = document.createElement("button");
      remove.className = "ghost"; remove.textContent = "删除";
      remove.addEventListener("click", async () => {
        if (!confirm(`删除记忆“${memory.title}”？它会进入可恢复的归档。`)) return;
        await api(`/api/memories/${memory.id}`, { method: "DELETE" });
        await Promise.all([loadMemories(), refreshHealth()]);
      });
      actions.append(remove);
    } else {
      const restore = document.createElement("button");
      restore.className = "ghost"; restore.textContent = "恢复为候选";
      restore.addEventListener("click", async () => {
        await api(`/api/memories/${memory.id}`, { method: "PATCH", body: JSON.stringify({ status: "candidate", reason: "restored in memory manager" }) });
        await Promise.all([loadMemories(), refreshHealth()]);
      });
      actions.append(restore);
    }
    card.append(actions);
    elements.memoryList.append(card);
  }
}

async function saveMemory(event) {
  event.preventDefault();
  const id = $("#memoryId").value;
  await api(id ? `/api/memories/${id}` : "/api/memories", {
    method: id ? "PATCH" : "POST",
    body: JSON.stringify({
      title: $("#memoryTitle").value,
      content: $("#memoryContent").value,
      kind: $("#memoryKind").value,
      status: $("#memoryStatus").value,
      importance: Number($("#memoryImportance").value || 3),
      ...(id ? { reason: "edited in memory manager" } : {}),
    }),
  });
  resetMemoryForm();
  toast(id ? "记忆已更新" : "记忆已保存");
  await Promise.all([loadMemories(), refreshHealth()]);
}

function editMemory(memory) {
  $("#memoryId").value = memory.id;
  $("#memoryTitle").value = memory.title;
  $("#memoryContent").value = memory.content;
  $("#memoryKind").value = memory.kind;
  $("#memoryStatus").value = memory.status;
  $("#memoryImportance").value = String(memory.importance ?? 3);
  $("#saveMemoryButton").textContent = "保存修改";
  $("#cancelMemoryEdit").hidden = false;
  $("#memoryTitle").focus();
}

function resetMemoryForm() {
  $("#memoryForm").reset();
  $("#memoryId").value = "";
  $("#memoryImportance").value = "3";
  $("#saveMemoryButton").textContent = "新建记忆";
  $("#cancelMemoryEdit").hidden = true;
}

const { loadBilling, openProvider } = initProviderPanel({ $, api, state, elements, toast, closeSidebar, refreshHealth });
const { loadTheme } = initThemeAndPersonality({ $, api, elements, toast, closeSidebar });

for (const id of ["#newChat", "#quickChat"]) {
  $(id).addEventListener("click", () => createConversation().catch(error => toast(error.message)));
}
$("#modelButton").addEventListener("click", () => openProvider().catch(error => toast(error.message)));
$("#settingsButton").addEventListener("click", () => $("#settingsSheet").showModal());
$("#chatOptions").addEventListener("click", () => $("#chatSheet").showModal());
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
$("#composer").addEventListener("submit", sendMessage);
$("#generateNow").addEventListener("click", event => sendMessage(event, true));
elements.input.addEventListener("input", resizeInput);
elements.input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("#composer").requestSubmit();
  }
});
$("#menuButton").addEventListener("click", openSidebar);
$("#closeSidebar").addEventListener("click", closeSidebar);
elements.sidebarBackdrop.addEventListener("click", closeSidebar);
$("#importFile").addEventListener("change", (event) => {
  const [file] = event.target.files;
  if (file) mergeExport(file).catch((error) => toast(error.message));
  event.target.value = "";
});
$("#openMemory").addEventListener("click", () => {
  loadMemories().then(() => {
    closeSidebar();
    elements.memoryDialog.showModal();
  }).catch((error) => toast(error.message));
});
elements.memoryIndicator.addEventListener("click", async () => {
  await loadMemories();
  elements.memoryDialog.showModal();
});
$("#closeMemory").addEventListener("click", () => elements.memoryDialog.close());
$("#extractRecent").addEventListener("click", () => extractMemories());
$("#extractOlder").addEventListener("click", event => extractMemories(event.currentTarget.dataset.before));
$("#memoryForm").addEventListener("submit", saveMemory);
$("#cancelMemoryEdit").addEventListener("click", resetMemoryForm);
$("#memoryFilter").addEventListener("change", () => loadMemories().catch((error) => toast(error.message)));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !$("dialog[open]")) closeSidebar();
});

async function openNotificationChat(id) {
  const conversation = await api("/api/conversations/" + encodeURIComponent(id));
  await selectConversation(conversation);
}

initNotifications({ $, api, toast, openNotificationChat });
const linkedChat = new URLSearchParams(location.search).get("chat");
Promise.all([loadTheme(), loadProjects(), refreshHealth(), loadConversations(!linkedChat)])
  .then(async () => {
    if (linkedChat) {
      history.replaceState(null, "", location.pathname);
      await openNotificationChat(linkedChat);
    }
  }).catch(error => toast(error.message));
