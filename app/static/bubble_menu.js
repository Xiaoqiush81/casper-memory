import { $, toast } from "./ui.js";

const source = bubble => bubble.dataset.source ?? bubble.textContent;

export function initBubbleMenu({ messages, input }, state, update) {
  const menu = $("#bubbleMenu"), tools = $("#bubbleTools"), focus = $("#bubbleFocus");
  const editor = $("#messageEditor"), field = $("#editText"), save = $("#saveMessage");
  for (const icon of tools.querySelectorAll("svg")) icon.setAttribute("viewBox", "0 0 24 24");
  const origin = new WeakMap();
  let target, hold;

  function layout() {
    if (!menu.open) return;
    if (!target?.isConnected) return menu.close();
    const rect = target.getBoundingClientRect();
    const edge = parseFloat(getComputedStyle(menu).paddingTop);
    const bottom = menu.clientHeight - parseFloat(getComputedStyle(menu).paddingBottom);
    const gap = 10, space = bottom - edge - gap;
    const right = target.closest(".user");
    const left = width => Math.min(menu.clientWidth - width - 12, Math.max(12, right ? rect.right - width : rect.left));
    const clone = focus.firstElementChild;
    clone.style.width = Math.min(rect.width, menu.clientWidth - 24) + "px";
    clone.style.maxHeight = Math.min(space * .48, Math.max(64, space - tools.scrollHeight - 2)) + "px";
    const h = clone.offsetHeight;
    const y = Math.max(edge, Math.min(bottom - h, rect.top));
    const below = bottom - y - h - gap, above = y - edge - gap;
    const up = below < tools.scrollHeight + 2 && above > below;
    tools.style.maxHeight = Math.min(space - h, Math.max(144, up ? above : below)) + "px";
    const top = up ? Math.max(y, edge + tools.offsetHeight + gap) : Math.min(y, bottom - tools.offsetHeight - gap - h);
    focus.style.left = left(clone.offsetWidth) + "px";
    focus.style.top = top + "px";
    tools.style.left = left(tools.offsetWidth) + "px";
    tools.style.top = (up ? top - tools.offsetHeight - gap : top + h + gap) + "px";
    tools.style.transformOrigin = (right ? "right " : "left ") + (up ? "bottom" : "top");
    clone.scrollTop = Math.max(0, top - rect.top);
  }

  function open(bubble) {
    const article = bubble?.closest(".message");
    if (!origin.has(article) || menu.open || editor.open) return;
    target = bubble;
    editor.dataset.message = article.dataset.message;
    tools.querySelector('[data-action="remove"]').lastChild.textContent =
      origin.get(article) ? "隐藏整条" : "删除整条";
    editor.dataset.chat = state.currentId;
    tools.querySelector('[data-action="edit"]').hidden = origin.get(article);
    const clone = bubble.cloneNode(true);
    clone.className = "bubble";
    clone.removeAttribute("style");
    focus.className = article.classList.contains("user") ? "user" : "assistant";
    focus.replaceChildren(clone);
    menu.showModal();
    tools.scrollTop = 0;
    layout();
  }

  window.addEventListener("resize", layout);
  menu.onclose = () => {
    if (!menu.open) { target = null; focus.replaceChildren(); }
  };
  menu.onclick = event => {
    const action = event.target.closest("[data-action]")?.dataset.action;
    if (!action) {
      if (event.target === menu) menu.close();
      return;
    }
    const article = target.closest(".message"), text = source(target);
    menu.close();
    if (action === "remove") return update(true);
    if (action === "copy") return copy(text);
    if (action === "quote") {
      const quote = "> " + text.replaceAll("\n", "\n> ") + "\n\n" + input.value;
      if (quote.length > input.maxLength) return toast("内容太长，请选一段字复制");
      input.value = quote;
      input.dispatchEvent(new Event("input"));
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
      return;
    }
    const select = action === "select";
    if (!select && origin.get(article)) return;
    field.value = select ? text : [...article.querySelectorAll(".bubble")].map(source).join("\n\n");
    field.readOnly = select;
    $("#editTitle").textContent = select ? "选一段字" : "编辑消息";
    $("#editNote").textContent = select ? "拖动选区调整要复制的文字。" :
      "保存后整条消息合为一个气泡。附件、后续回复和已保存的记忆保持不变。";
    save.textContent = select ? "复制选中" : "保存修改";
    editor.showModal();
    if (select) field.select();
    else field.setSelectionRange(field.value.length, field.value.length);
  };

  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      toast("已复制");
      return true;
    } catch {
      toast("请用「选一段字」手动复制");
      return false;
    }
  }
  $("#cancelEdit").onclick = $("#discardEdit").onclick = () => editor.close();
  $("#editMessageForm").onsubmit = async event => {
    event.preventDefault();
    if (field.readOnly) {
      const text = field.value.slice(field.selectionStart, field.selectionEnd);
      if (text && await copy(text)) editor.close();
      return;
    }
    save.disabled = true;
    try { await update(false); } finally { save.disabled = false; }
  };

  function cancel() {
    clearTimeout(hold?.timer);
    hold = null;
  }
  function hit(event) {
    if (!event.target.closest("a,button")) return event.target.closest(".message[data-message] .bubble");
  }
  messages.addEventListener("pointerdown", event => {
    cancel();
    const bubble = hit(event);
    if (!bubble || !event.isPrimary || event.button !== 0) return;
    hold = { x: event.clientX, y: event.clientY, timer: setTimeout(() => {
      cancel();
      open(bubble);
    }, 440) };
  });
  messages.addEventListener("pointermove", event => {
    if (hold && Math.hypot(event.clientX - hold.x, event.clientY - hold.y) > 9) cancel();
  });
  for (const name of ["pointercancel","pointerup","scroll","pointerleave"]) messages.addEventListener(name, cancel);
  messages.addEventListener("contextmenu", event => {
    const bubble = hit(event);
    if (bubble) { event.preventDefault(); cancel(); open(bubble); }
  });
  messages.addEventListener("click", event => {
    if (!getSelection()?.toString()) open(hit(event));
  });

  return (article, message) => {
    article.dataset.message = message.id;
    origin.set(article, message.external_id != null);
    if (message.delivery === "pending") article.dataset.pending = "";
    const label = article.querySelector(".message-label");
    if (message.metadata?.edited) label.classList.add("edited");
    const button = document.createElement("button");
    button.className = "message-action";
    button.textContent = "•••";
    button.ariaLabel = "消息操作";
    button.setAttribute("aria-haspopup", "dialog");
    button.onclick = () => open(article.querySelector(".bubble"));
    label.append(button);
  };
}
