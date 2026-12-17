import { panel, loadSection } from "./panels.js?v=79";
import { $, api, toast, button, el } from "./ui.js";

export function initMemoryPanel({ state, elements, closeSidebar, refreshHealth, loadBilling }) {
  const selectPane = panel(elements.memoryDialog, ["我的记忆", "写记忆", "提炼"]);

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
      await Promise.all([loadBilling(), refreshHealth()]);
    }
  }

  async function loadMemories() {
    const filter = $("#memoryFilter").value;
    const url = "/api/memories" + (filter ? "?status=" + encodeURIComponent(filter) : "");
    await loadSection(elements.memoryList, "记忆", () => api(url), renderMemories);
  }

  function renderMemories(memories) {
    elements.memoryList.replaceChildren();
    if (!memories.length) {
      elements.memoryList.append(el("p", "目前没有记忆。先手工放一条，或从当前对话提炼。"));
      return;
    }
    for (const memory of memories) {
      const card = el("article", null, "memory-card");
      const header = el("header");
      const status = el("span", null, "memory-status");
      const baseStatus = { active: "已启用", candidate: "候选", archived: "已删除", rejected: "已拒绝" }[memory.status] || memory.status;
      status.textContent = memory.status === "active" && Number(memory.importance) >= 5 ? `${baseStatus} · 核心常驻` : `${baseStatus} · ★${memory.importance ?? 3}`;
      header.append(el("strong", memory.title), status);
      card.append(header, el("p", memory.content));
      if (memory.sources?.length) {
        const details = el("details");
        details.append(el("summary", "查看原文节选"), ...memory.sources.map(text => el("p", text)));
        card.append(details);
      }
      const actions = el("div", null, "memory-card-actions");
      if (memory.status === "candidate") {
        async function approve(old) {
          if (old && !confirm(`启用「${memory.title}」并归档「${old.title}」？会沿用旧记忆的重要度。`)) return;
          await api(`/api/memories/${memory.id}`, {
            method: "PATCH",
            body: JSON.stringify({ status: "active", replace_id: old?.id, reason: "approved in memory manager" }),
          });
          await Promise.all([loadMemories(), refreshHealth()]);
        }
        const activate = button("审核并启用", () => approve().catch(error => toast(error.message)));
        const compare = button("对照旧记忆", async () => {
          try {
            const matches = await api(`/api/memories/${memory.id}/related`);
            if (!matches.length) return toast("没找到相关的已启用记忆");
            compare.remove();
            for (const old of matches) {
              const text = el("p", `已启用 · ${old.title}（★${old.importance}）\n${old.content}`);
              card.append(text, button("用本条候选替换它", () => approve(old).catch(error => toast(error.message))));
            }
          } catch (error) { toast(error.message); }
        });
        actions.append(activate, compare);
      }
      actions.append(button("编辑", () => editMemory(memory)));
      const archived = memory.status === "archived";
      actions.append(button(archived ? "恢复为候选" : "删除", async () => {
        if (!archived && !confirm(`删除记忆“${memory.title}”？它会进入可恢复的归档。`)) return;
        await api(`/api/memories/${memory.id}`, archived ? {
          method: "PATCH", body: JSON.stringify({ status: "candidate", reason: "restored in memory manager" }),
        } : { method: "DELETE" });
        await Promise.all([loadMemories(), refreshHealth()]);
      }));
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
    selectPane("写记忆");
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
    selectPane();
    $("#memoryForm").reset();
    $("#memoryId").value = "";
    $("#memoryImportance").value = "3";
    $("#saveMemoryButton").textContent = "新建记忆";
    $("#cancelMemoryEdit").hidden = true;
  }

  function openMemory() {
    closeSidebar();
    selectPane();
    elements.memoryDialog.showModal();
    loadMemories();
  }
  function reviewCandidates() {
    $("#memoryFilter").value = "candidate";
    openMemory();
  }
  $("#openMemory").addEventListener("click", openMemory);
  elements.memoryIndicator.addEventListener("click", openMemory);
  $("#closeMemory").addEventListener("click", () => elements.memoryDialog.close());
  $("#extractRecent").addEventListener("click", () => extractMemories());
  $("#extractOlder").addEventListener("click", event => extractMemories(event.currentTarget.dataset.before));
  $("#memoryForm").addEventListener("submit", saveMemory);
  $("#cancelMemoryEdit").addEventListener("click", resetMemoryForm);
  $("#memoryFilter").addEventListener("change", () => loadMemories().catch((error) => toast(error.message)));
  return { reviewCandidates };
}
