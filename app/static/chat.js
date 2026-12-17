import { initBubbleMenu } from "./bubble_menu.js?v=128";
import { $, api, toast, historyButton } from "./ui.js";
import { frameQueue } from "./frame_queue.js";
import { initAttachments } from "./attachments.js?v=148";
import { initMessageView, renderContent } from "./message_view.js?v=150";

export function initChat({ state, elements, loadConversations, createConversation, loadBilling, reviewCandidates }) {
  const { renderAttachments, releasePreviews, appendAttachments } = initAttachments({state, elements});
  const addMessage = initMessageView({elements, appendAttachments, state, reviewCandidates});

  function syncReplyMode() {
    const manual = state.manual || state.pending;
    $("#manualMode").textContent = manual ? "手动回复" : "即时回复";
    $("#manualMode").setAttribute("aria-pressed", String(manual));
    $("#generateNow").hidden = !state.pending;
    elements.input.placeholder = manual ? "可以连发，最后点生成" : "给爸爸发信息……";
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
  const messageActions = initBubbleMenu(elements, state, updateMessage);
  async function updateMessage(remove) {
    const chat = state.currentId;
    const id = editor.dataset.message;
    const article = elements.messages.querySelector(`[data-message="${CSS.escape(id)}"]`);
    if (!article || editor.dataset.chat !== String(chat)) return;
    const text = $("#editText").value.trim();
    if (remove && !confirm("从聊天和检索中删除这条消息？原始数据、已保存记忆和计费记录会保留。")) return;
    if (!remove && !text) return;
    try {
      await api(`/api/conversations/${chat}/messages/${editor.dataset.message}`,
        remove ? {method: "DELETE"} : {method: "PATCH", body: JSON.stringify({message: text})});
      if (editor.dataset.message === id) editor.close();
      if (state.currentId !== chat) return;
      if (!article.isConnected) return;
      if (remove) {
        releasePreviews(article);
        article.remove();
        if (!elements.messages.querySelector(".message")) await reloadMessages(chat);
      } else {
        article.querySelector(".thought-summary")?.remove();
        article.querySelectorAll(".bubble + .bubble").forEach(node => node.remove());
        renderContent(article.querySelector(".bubble"), text, article.classList.contains("assistant"));
        article.querySelector(".message-label").classList.add("edited");
      }
      state.pending = !!elements.messages.querySelector("[data-pending]");
      syncReplyMode();
      await loadConversations();
    } catch (error) {
      if (remove) toast(error.message);
      else $("#editNote").textContent = error.message;
    }
  }
  function showStatus(text) {
    const label = $("#turnStatus");
    label.hidden = !text;
    label.textContent = text;
  }
  const next = $("#sendNext");
  const mic = $("#voiceNote");
  let queued = null;
  function resetNext() {
    queued = null;
    next.hidden = true;
    next.textContent = "下轮发送";
  }
  next.onclick = () => {
    if (queued) {
      resetNext();
      next.hidden = false;
    } else if (elements.input.value.trim()) {
      queued = {chat: state.currentId, text: elements.input.value};
      next.textContent = "取消下轮发送";
      toast("回复结束后发送，编辑或切换窗口会取消");
    } else toast("先在输入框写下补充的话");
  };
  elements.input.addEventListener("input", () => {
    if (queued) next.click();
  });
  let pageRequest = 0;
  async function reloadMessages(conversationId, page) {
    $("#bubbleMenu").close();
    editor.close();
    showStatus("");
    resetNext();
    pageRequest++;
    state.pending = false;
    syncReplyMode();
    releasePreviews(elements.messages);
    elements.messages.replaceChildren(elements.emptyState);
    elements.emptyState.hidden = !!conversationId;
    elements.messages.setAttribute("aria-busy", String(!!conversationId));
    const request = pageRequest;
    try {
      if (conversationId) await loadMessagePage(conversationId, null, null, page);
    } finally {
      if (request === pageRequest) {
        elements.messages.removeAttribute("aria-busy");
        elements.emptyState.hidden = !!elements.messages.querySelector(".message");
      }
    }
  }

  async function loadMessagePage(conversationId, before = null, previousButton = null, page) {
    const request = pageRequest;
    const messages = page ?? await api(`/api/conversations/${conversationId}/messages${before ? `?before=${encodeURIComponent(before)}` : ""}`);
    if (state.currentId !== conversationId || request !== pageRequest) return;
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
    renderMessages(messages, fragment);
    elements.messages.prepend(fragment);
    elements.messages.scrollTop = before
      ? oldTop + elements.messages.scrollHeight - oldHeight
      : elements.messages.scrollHeight;
  }

  function renderMessages(messages, fragment) {
    for (const message of messages) {
      const article = addMessage(message.role, message.content, {
        breaks: message.metadata?.breaks, target: fragment, model: message.metadata?.model, attachments: message.metadata?.attachments || [],
        usage: message.metadata?.usage, stats: message.metadata?.context_stats, edited: message.metadata?.edited,
      });
      article.classList.add("history-message");
      if (message.metadata?.proactive) article.querySelector(".message-label").append(" · 主动问候");
      messageActions(article, message);
    }
  }

  async function syncMessages(id) {
    if (elements.send.disabled) return;
    const list = elements.messages;
    const last = list.querySelector("[data-message]:last-child");
    const request = pageRequest;
    const page = await api(`/api/conversations/${id}/messages`);
    if (request !== pageRequest || elements.send.disabled ||
        last !== list.querySelector("[data-message]:last-child")) return;
    const index = page.findIndex(item => item.id === last?.dataset.message);
    if (index < 0 || last.hasAttribute("data-pending")) {
      if (last || page.length) await reloadMessages(id, page);
      return;
    }
    const added = page.slice(index + 1);
    if (!added.length) return;
    const pinned = list.scrollHeight - list.scrollTop - list.clientHeight < 60;
    const fragment = document.createDocumentFragment();
    renderMessages(added, fragment);
    list.append(fragment);
    state.pending = added.some(item => item.delivery === "pending");
    syncReplyMode();
    if (pinned) list.scrollTop = list.scrollHeight;
  }

  async function sendMessage(event, generate = false) {
    event.preventDefault();
    if (elements.send.disabled) return;
    if (mic.getAttribute("aria-pressed") === "true") return toast("请先结束录音");
    const message = elements.input.value.trim() || (!generate && state.attachments.length
      ? (state.attachments.every(a => a.media_type.startsWith("audio/")) ? "[语音]" : "[附件]") : "");
    if (!generate && !message) return;
    if (generate && (message || state.attachments.length)) return toast("请先发送输入框里的内容，再开始生成");
    if (!state.currentId) {
      elements.send.disabled = true;
      try {
        await createConversation();
      } catch (error) {
        return toast(`新建对话失败 · ${error.message}`);
      } finally {
        elements.send.disabled = false;
      }
    }
    const conversationId = state.currentId;
    const view = pageRequest;
    const sameView = () => view === pageRequest && state.currentId === conversationId;
    const queue = !generate && (state.manual || state.pending);
    const attachments = [...state.attachments];
    let outgoing;
    if (!generate) {
      state.attachments = [];
      renderAttachments();
      elements.input.value = "";
      resizeInput();
      outgoing = addMessage("user", message, {attachments});
    }
    elements.send.disabled = true;
    elements.send.ariaBusy = "true";
    mic.disabled = true;
    next.hidden = queue;
    let completed = false;
    elements.attach.disabled = true;
    let preview, output;
    const list = elements.messages;
    const nearBottom = () => list.scrollHeight - list.scrollTop - list.clientHeight < 60;
    const stream = frameQueue(text => {
      if (!sameView()) return;
      const pinned = nearBottom();
      if (!preview) {
        const top = list.scrollTop;
        preview = addMessage("assistant", "");
        output = preview.querySelector(".bubble").appendChild(document.createTextNode(""));
        if (!pinned) list.scrollTop = top;
      }
      output.appendData(text);
      if (pinned) list.scrollTop = list.scrollHeight;
    });
    if (!queue) showStatus("正在输入…");
    function onDelta(text, status) {
      if (!sameView()) return;
      if (status === "recording") return showStatus("正在录音…");
      showStatus("");
      stream.push(text);
    }
    try {
      const result = generate
        ? await api(`/api/conversations/${conversationId}/generate?stream=true`, {method: "POST", onDelta})
        : await api(queue ? "/api/chat/pending" : "/api/chat?stream=true", {
            onDelta: queue ? undefined : onDelta,
            method: "POST",
            body: JSON.stringify({conversation_id: conversationId, message, attachment_ids: attachments.map(item => item.id)}),
          });
      stream.cancel();
      const readingAt = preview && !nearBottom() ? list.scrollTop : null;
      preview?.remove();
      if (queue) {
        if (sameView()) {
          messageActions(outgoing, {id: result.id, delivery: "pending"});
          state.pending = true;
          syncReplyMode();
        }
        return;
      }
      if (sameView()) {
        if (generate) {
          for (const article of elements.messages.querySelectorAll("[data-pending]")) {
            delete article.dataset.pending;
          }
          state.pending = false;
          syncReplyMode();
        } else {
          messageActions(outgoing, {id: result.user_message_id});
        }
        elements.model.textContent = `${result.provider} · ${result.model}`;
        const reply = addMessage("assistant", result.message.content, {
          breaks: result.message.breaks, attachments: result.message.attachments || [],
          arrival: readingAt !== null || document.hidden ? null : preview ? "streamed" : "delivered",
          memories: result.memories, model: result.model, usage: result.usage, stats: result.context_stats,
        });
        messageActions(reply, result.message);
        completed = true;
        if (readingAt !== null) list.scrollTop = readingAt;
      }
      loadConversations().catch(error => toast(error.message));
      if (result.usage) loadBilling().catch(error => toast(error.message));
    } catch (error) {
      stream.cancel();
      preview?.remove();
      // A notification may already have restored the committed reply while
      // the previous preview connection was suspended.
      if (sameView() || queue) toast(error.message);
      if (sameView()) {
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
      stream.cancel();
      showStatus("");
      elements.send.disabled = false;
      elements.send.ariaBusy = "false";
      mic.disabled = false;
      const sendNext = completed && sameView() && queued?.chat === conversationId && queued.text === elements.input.value;
      resetNext();
      elements.attach.disabled = false;
      if (sendNext) $("#composer").requestSubmit();
      else if (sameView()) elements.input.focus();
      else if (state.currentId) syncMessages(state.currentId).catch(error => toast(error.message));
    }
  }

  function resizeInput() {
    const list = elements.messages;
    const pinned = list.scrollHeight - list.scrollTop - list.clientHeight < 2;
    const previous = elements.input.style.height;
    elements.input.style.height = "auto";
    elements.input.style.height = `${Math.min(elements.input.scrollHeight, 180)}px`;
    if (pinned && previous !== elements.input.style.height) list.scrollTop = list.scrollHeight;
  }

  $("#composer").addEventListener("submit", sendMessage);
  $("#generateNow").addEventListener("click", event => sendMessage(event, true));
  elements.input.addEventListener("input", resizeInput);
  elements.input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      $("#composer").requestSubmit();
    }
  });

  return { reloadMessages, syncMessages };
}
