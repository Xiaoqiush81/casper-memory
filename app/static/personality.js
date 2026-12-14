import { loadSection } from "./panels.js?v=79";
import { $, api, toast, downloadJson } from "./ui.js";

export function initPersonality({ elements, closeSidebar }) {
  function renderPersonality(payload) {
    elements.personalityPath.value = payload.path;
    elements.personalityEditor.value = JSON.stringify(payload.document, null, 2);
  }

  async function openPersonality() {
    closeSidebar();
    elements.personalityDialog.showModal();
    await loadSection($("#personalityForm"), "人格配置", () => api("/api/personality"), renderPersonality);
  }

  async function savePersonality(event) {
    event.preventDefault();
    let doc;
    try {
      doc = JSON.parse(elements.personalityEditor.value);
    } catch (error) {
      toast(`JSON 格式错误：${error.message}`);
      return;
    }
    const payload = await api("/api/personality", {
      method: "PUT",
      body: JSON.stringify(doc),
    });
    elements.personalityPath.value = payload.path;
    elements.personalityEditor.value = JSON.stringify(payload.document, null, 2);
    toast("人格文件已保存并同步");
  }

  function exportPersonality() {
    try {
      downloadJson(JSON.parse(elements.personalityEditor.value), "casper-personality.json");
    } catch (error) {
      toast(`JSON 格式错误：${error.message}`);
    }
  }

  $("#openPersonality").addEventListener("click", () => openPersonality().catch((error) => toast(error.message)));
  $("#closePersonality").addEventListener("click", () => elements.personalityDialog.close());
  $("#personalityForm").addEventListener("submit", (event) => savePersonality(event).catch((error) => toast(error.message)));
  $("#exportPersonality").addEventListener("click", exportPersonality);
  $("#personalityImport").addEventListener("change", async (event) => {
    const [file] = event.target.files;
    if (!file) return;
    try {
      const doc = JSON.parse(await file.text());
      elements.personalityEditor.value = JSON.stringify(doc, null, 2);
      toast("人格文件已载入；确认后点击保存并同步");
    } catch (error) {
      toast(`无法读取人格文件：${error.message}`);
    } finally {
      event.target.value = "";
    }
  });
}
