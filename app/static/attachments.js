import { $, api, toast, historyButton } from "./ui.js";

export function initAttachments({ state, elements }) {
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
        if (state.attachments.length >= state.maxFiles) throw new Error(`每轮最多 ${state.maxFiles} 个附件`);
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


  function appendAttachments(article, attachments) {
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
        if (state.attachments.length >= state.maxFiles) throw new Error(`每轮最多 ${state.maxFiles} 个附件`);
        if (!state.attachments.some((value) => value.id === item.id)) state.attachments.push(item);
        renderAttachments();
      });
      if (!["application/pdf","application/zip","application/vnd.openxmlformats-officedocument.wordprocessingml.document"].includes(item.media_type)) row.append(button);
      else row.append(document.createTextNode(item.name));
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
  }

  return { appendAttachments, renderAttachments, releasePreviews };
}
