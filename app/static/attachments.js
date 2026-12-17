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
    const files = [...event.target.files];
    event.target.value = "";
    await upload(files);
  });

  async function upload(files, chat = state.currentId) {
    const button = $("#attachButton");
    if (elements.send.disabled) return toast("请等当前消息处理完再加附件");
    button.disabled = true;
    elements.send.disabled = true;
    try {
      for (const file of files) {
        if (state.attachments.length >= state.maxFiles) throw new Error(`每轮最多 ${state.maxFiles} 个附件`);
        const form = new FormData();
        form.append("file", file);
        const item = await api("/api/attachments", { method: "POST", body: form });
        if (chat !== state.currentId) throw new Error("已切换对话，附件没有发送。");
        if (!state.attachments.some((value) => value.id === item.id)) state.attachments.push(item);
        renderAttachments();
        if (item.reused) toast("已复用本地附件，不重复保存");
      }
    } catch (error) { toast(error.message); }
    finally { button.disabled = false; elements.send.disabled = false; }
  }

  const mic = $("#voiceNote");
  let recorder;
  if (navigator.mediaDevices?.getUserMedia && window.MediaRecorder) {
    mic.hidden = false;
    mic.onclick = async () => {
      if (recorder) {
        if (recorder.state === "recording") recorder.stop();
        return;
      }
      mic.disabled = true;
      let stream;
      const stop = () => stream?.getTracks().forEach(track => track.stop());
      try {
        const status = await api("/api/plugins");
        if (!status.native_audio && !(status.voice?.listen && status.tools.some(t => t.id === "voice" && t.enabled)))
          throw new Error("请在模型档案开启直接听语音，或在插件管理配置并开启语音转写。");
        if (state.attachments.length >= state.maxFiles) throw new Error("请先发送本轮附件");
        const chat = state.currentId;
        stream = await navigator.mediaDevices.getUserMedia({audio:true});
        const type = ["audio/mp4", "audio/webm", "audio/ogg"].find(t => MediaRecorder.isTypeSupported(t));
        if (!type) throw new Error("浏览器不支持录音，请上传音频文件。");
        if (elements.send.disabled || chat !== state.currentId) { stop(); return; }
        const rec = new MediaRecorder(stream, {mimeType:type});
        const chunks = [];
        let size = 0;
        const cancel = () => {
          chunks.length = 0;
          rec.ondataavailable = null;
          if (rec.state === "recording") rec.stop();
          stop();
        };
        rec.ondataavailable = e => {
          size += e.data.size;
          if (size > 16 * 1024 * 1024) { cancel(); toast("录音超过 16 MB，已停止"); }
          else if (e.data.size) chunks.push(e.data);
        };
        rec.onerror = cancel;
        rec.onstop = async () => {
          stop();
          window.removeEventListener("pagehide", cancel);
          recorder = null;
          mic.textContent = "录语音";
          mic.setAttribute("aria-pressed", "false");
          if (!chunks.length) return;
          if (state.currentId !== chat) return toast("已切换对话，录音没有附加。");
          const ext = type === "audio/mp4" ? "m4a" : type.split("/")[1];
          await upload([new File(chunks, "语音." + ext, {type})]);
        };
        rec.start(1000);
        recorder = rec;
        window.addEventListener("pagehide", cancel, {once:true});
        mic.textContent = "结束录音";
        mic.setAttribute("aria-pressed", "true");
      } catch (error) { stop(); toast(error.message); }
      finally { mic.disabled = false; }
    };
  }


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
      if (item.media_type.startsWith("audio/")) {
        const play = historyButton("播放语音", async () => {
          const blob = await api("/api/attachments/" + item.id, {responseType:"blob"});
          if (!play.isConnected) return;
          const audio = document.createElement("audio");
          audio.controls = true;
          audio.style.maxWidth = "100%";
          audio.src = URL.createObjectURL(blob);
          audio.onloadeddata = audio.onerror = () => URL.revokeObjectURL(audio.src);
          play.replaceWith(audio);
          audio.play().catch(() => {});
        });
        article.append(play);
      }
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
