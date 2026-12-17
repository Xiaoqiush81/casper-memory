import { enterPage } from "./motion.js?v=95";
import { $, api, toast, historyButton } from "./ui.js";

const time = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });

export function initLibrary({ state, selectConversation, createConversation, openProjectDialog, closeSidebar, openSidebar }) {
  const panel = $("#library");
  const search = $("#chatSearch");
  const recent = $("#conversationList");
  const chats = $("#libraryChats");
  const projects = $("#projectList");
  let page = null;
  const project = () => state.projects.find(p => p.id === page?.id);
  let searchTimer;
  const report = error => { if (error.name !== "AbortError") toast(error.message); };

  function invalidate(list) {
    list.controller?.abort();
    list.request = null;
    list.removeAttribute("aria-busy");
  }

  async function load(list, projectId, term, before, selectFirst = false) {
    const params = new URLSearchParams();
    if (projectId) params.set("project_id", projectId);
    if (term) params.set("search", term);
    if (before) params.set("before", before);
    const request = Symbol();
    invalidate(list);
    const controller = new AbortController();
    list.controller = controller;
    list.request = request;
    list.setAttribute("aria-busy", "true");
    let rows;
    try {
      rows = await api(`/api/conversations?${params}`, { signal: controller.signal });
    } catch (error) {
      if (error.name === "AbortError") return;
      throw error;
    } finally {
      if (request === list.request) list.removeAttribute("aria-busy");
    }
    if (request !== list.request) return;
    if (!before) list.replaceChildren();
    list.querySelector(".history-more")?.remove();
    if (!before && !rows.length) {
      const empty = document.createElement("p");
      empty.className = "library-empty";
      empty.textContent = term ? "没有找到匹配的对话" : projectId && list === chats ? "项目里还没有对话，点上方按钮开始聊天" : "还没有对话";
      list.append(empty);
    }
    for (const row of rows) {
      const button = document.createElement("button");
      button.className = "conversation-item";
      button.classList.toggle("active", row.id === state.currentId);
      button.dataset.id = row.id;
      const name = document.createElement("strong");
      name.textContent = (row.daily ? "日常 · " : "") + row.title;
      button.append(name);
      button.title = `${row.message_count} 条 · ${time.format(row.updated_at * 1000)}`;
      if (list === chats) {
        const meta = document.createElement("small");
        const group = !projectId && state.projects.find(p => p.id === row.project_id);
        meta.textContent = (group ? group.name + " · " : "") + button.title;
        button.append(meta);
      }
      button.onclick = () => selectConversation(row).catch(report);
      list.append(button);
    }
    if (rows.length === 50) list.append(historyButton("加载更早的对话", () =>
      load(list, projectId, term, rows.at(-1).id)));
    if (selectFirst && !state.navigation && !state.currentId && rows.length && !page) await selectConversation(rows[0]);
  }

  function refresh() {
    if (!page) return;
    const item = project();
    if (page.id && !item) return back();
    const index = page.view === "projects";
    $("#libraryTitle").textContent = item?.name || (index ? "项目" : "搜索对话");
    $("#newProject").hidden = !index;
    $("#projectChat").hidden = $("#editProject").hidden = !item;
    search.placeholder = item ? "搜索此项目的对话" : index ? "搜索项目" : "搜索全部对话标题";
    search.setAttribute("aria-label", search.placeholder);
    projects.hidden = !index;
    chats.hidden = index;
    const term = search.value.trim();
    if (!index) {
      load(chats, item?.id, term).catch(report);
      return;
    }
    projects.replaceChildren();
    for (const p of state.projects) {
      if (!p.name.toLowerCase().includes(term.toLowerCase())) continue;
      const button = document.createElement("button");
      button.className = "project-item";
      const name = document.createElement("span");
      name.textContent = p.name;
      const count = document.createElement("small");
      count.textContent = p.conversation_count + " 段对话";
      button.append($("#projects svg").cloneNode(true), name, count);
      button.onclick = () => openProject(p.id);
      projects.append(button);
    }
    if (!projects.childElementCount) projects.textContent = term ? "没找到这个项目" : "还没有项目";
  }

  function show(next) {
    clearTimeout(searchTimer);
    invalidate(chats);
    const previousDepth = page?.depth || 0;
    page = next;
    closeSidebar();
    panel.hidden = !page;
    $(".chat-panel").hidden = !!page;
    if (!page) return;
    search.value = next.term || "";
    chats.replaceChildren();
    $(".library-scroll").scrollTop = 0;
    refresh();
    enterPage(panel, page.depth < previousDepth);
    if (page.view === "search") search.focus();
    else $("#libraryTitle").focus();
  }

  function open(next) {
    if (page?.view === next.view) return;
    if (page) history.replaceState({library: {...page, term: search.value}}, "");
    next.depth = page ? page.depth + 1 : next.depth || 1;
    history.pushState({library: next}, "");
    show(next);
  }

  function close() {
    if (!page) return;
    const depth = page.depth;
    show(null);
    history.go(-depth);
  }

  function openProject(id) {
    if (!page) history.pushState({library: {view: "projects", depth: 1}}, "");
    open({ view: "project", id, depth: 2 });
  }

  function back() {
    if (page) history.back();
  }

  window.addEventListener("popstate", event => {
    const next = event.state?.library;
    const fromPage = !!page;
    if (next || fromPage) show(next || null);
    if (fromPage && !next && matchMedia("(max-width: 760px)").matches) openSidebar();
  });
  $("#libraryBack").onclick = back;
  $("#libraryClose").onclick = close;
  $("#projects").onclick = () => open({ view: "projects" });
  $("#openSearch").onclick = () => open({ view: "search" });
  $("#newProject").onclick = () => openProjectDialog();
  $("#editProject").onclick = () => openProjectDialog(project());
  $("#projectChat").onclick = () => createConversation(page.id).catch(report);
  $("#parentProject").onclick = () => openProject(state.currentConversationProjectId);
  function searchChanged(event) {
    clearTimeout(searchTimer);
    invalidate(chats);
    if (event.isComposing) return;
    if (page?.view === "projects") refresh();
    else searchTimer = setTimeout(refresh, 180);
  }
  search.oninput = searchChanged;
  search.oncompositionend = searchChanged;

  return { loadRecent: first => load(recent, "__recent__", "", null, first), refresh, openProject, close, back };
}
