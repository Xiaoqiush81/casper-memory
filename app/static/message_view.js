import { pluginReport } from "./plugin_panel.js?v=120";
import { api } from "./ui.js";

export function renderContent(bubble, text, assistant) {
  bubble.replaceChildren();
  delete bubble.dataset.source;
  let offset = 0;
  if (assistant) {
    for (const match of text.matchAll(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/gi)) {
      const link = document.createElement("a");
      link.href = match[2];
      link.textContent = match[1];
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      bubble.append(text.slice(offset, match.index), link);
      offset = match.index + match[0].length;
    }
  }
  if (offset) bubble.dataset.source = text;
  bubble.append(text.slice(offset));
}

function formatUsage(usage) {
  if (!usage || (!usage.input_tokens && !usage.output_tokens)) return "";
  const input = Number(usage.input_tokens || 0);
  const output = Number(usage.output_tokens || 0);
  const cached = Number(usage.cached_input_tokens || 0);
  const cacheNote = cached > 0 && input > 0
    ? `（缓存命中 ${cached.toLocaleString()} · ${Math.round((cached / input) * 100)}%）`
    : "";
  const cost = usage.provider === "codex-cli" ? "Codex 额度" : usage.estimated_cost == null ? "费用未知" : `${usage.currency} ${usage.estimated_cost.toFixed(6)}`;
  return `${cost} · Token：输入 ${input.toLocaleString()}${cacheNote} · 输出 ${output.toLocaleString()}`;
}

function sourceDetails(stats, panel, article, chat) {
  const parts = [];
  for (const part of stats.parts || []) {
    if (part.error) {
      const notice = document.createElement("small");
      notice.textContent = `已跳过 ${part.label}（${part.error}）`;
      panel.append(notice);
    } else if (part.sources?.length) {
      parts.push(`${part.label} ${part.sources.length} 段`);
    }
  }
  if (!stats.parts && Object.entries(stats).some(([k, v]) => k.endsWith("_sources") && v?.length)) {
    parts.push("历史参考");
  }
  if (!parts.length) return;
  const details = document.createElement("details");
  details.className = "used-memory recall-sources";
  const summary = document.createElement("summary");
  summary.textContent = parts.join(" · ") + " · 查看原文";
  const body = document.createElement("div");
  details.append(summary, body);
  panel.append(details);
  details.ontoggle = async () => {
    if (!details.open) return;
    body.textContent = "正在读取…";
    try {
      const rows = await api(`/api/conversations/${chat}/messages/${article.dataset.message}/sources`);
      body.textContent = rows.length ? "" : "原文已不可见或不在当前检索范围。";
      for (const row of rows) {
        const title = document.createElement("strong");
        title.textContent = row.conversation_title + " · " + new Date(row.created_at * 1000).toLocaleDateString();
        body.append(title);
        for (const message of [row.previous, row, row.next].filter(Boolean)) {
          const line = document.createElement("p");
          line.textContent = (message.role === "user" ? "小猪：" : "Casper：") + message.content;
          if (message !== row) line.className = "neighbor";
          body.append(line);
        }
      }
    } catch (error) {
      body.textContent = error.message;
    }
  };
}

function replyDetails(article, label, chat, { model, memories, usage, stats }, reviewCandidates) {
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "reply-toggle";
  toggle.textContent = "详情";
  toggle.setAttribute("aria-label", "回复详情");
  toggle.setAttribute("aria-expanded", "false");
  label.append(toggle);

  const panel = document.createElement("div");
  panel.className = "reply-details";
  panel.hidden = true;
  article.append(panel);
  toggle.onclick = () => {
    panel.hidden = !panel.hidden;
    toggle.setAttribute("aria-expanded", String(!panel.hidden));
    if (panel.hidden) {
      panel.replaceChildren();
      return;
    }
    const line = text => {
      if (!text) return;
      const row = document.createElement("div");
      row.textContent = text;
      panel.append(row);
    };
    if (model) line("模型 · " + model);
    line(formatUsage(usage));
    if (usage?.requests) line("模型回报 " + usage.requests + " 次");
    if (memories.length) {
      const source = stats?.semantic_recall ? "本轮参考（含语义召回）" : "本轮参考";
      line(source + " · " + memories.map(item => item.title).join("、"));
    }
    if (!stats) return;
    if (stats.history_chars_sent != null) {
      line("对话 " + stats.history_chars_sent + " 字 · 核心记忆 " + (stats.core_memory_chars_sent || 0)
        + " 字 · 动态记忆 " + (stats.memory_chars_sent || 0) + " 字");
    }
    if (stats.estimated_text_tokens != null) {
      const over = stats.estimated_text_tokens > stats.text_token_budget ? "（已超目标）" : "";
      line("基础文本约 " + stats.estimated_text_tokens + " / " + stats.text_token_budget + " Token" + over);
      line("系统含核心记忆 " + stats.system_tokens + " · 对话含本轮 " + stats.history_tokens
        + " · 参考资料 " + stats.reference_tokens + " · 裁去旧消息 " + stats.history_messages_omitted + " 条");
      line("估算不含图片、补查、监工追加内容及 Codex 内部上下文。");
    }
    for (const part of stats.parts || []) {
      if (!part.error && !part.plugin) line(part.label + " 约 " + part.tokens + " Token");
    }
    if (stats.plugins) pluginReport(stats).forEach(line);
    if (stats.worker_usage) line("委派 · " + formatUsage({ ...stats.worker_usage, provider: "codex-cli" }));
    sourceDetails(stats, panel, article, chat);
    if (stats.proposed_memory) {
      const review = document.createElement("button");
      review.className = "pill";
      review.textContent = "本轮提议 · " + stats.proposed_memory + " · 查看候选";
      review.onclick = reviewCandidates;
      panel.append(review);
    }
  };
}

export function initMessageView({ elements, appendAttachments, state, reviewCandidates }) {
  function addMessage(role, content, {memories = [], model = "", target = elements.messages, attachments = [], usage, stats, edited = false, breaks = [], arrival = null} = {}) {
    elements.emptyState.hidden = true;
    const article = document.createElement("article");
    article.className = `message ${role}`;
    const label = document.createElement("div");
    label.className = "message-label";
    label.textContent = role === "user" ? "小猪" : "Casper";
    article.append(label);
    if (!edited && role === "assistant" && typeof stats?.reasoning_summary === "string" && stats.reasoning_summary.trim()) {
      const details = document.createElement("details");
      details.className = "thought-summary";
      const title = document.createElement("summary");
      title.textContent = "思考摘要";
      const body = document.createElement("p");
      body.textContent = stats.reasoning_summary;
      details.append(title, body);
      article.append(details);
    }
    // Old or edited messages without valid UTF-16 boundaries stay in one bubble.
    if (!Array.isArray(breaks) || breaks.length > 3 || !breaks.every((n, i) =>
      Number.isInteger(n) && n > (i ? breaks[i - 1] + 2 : 0) &&
      n + 2 < content.length && content.slice(n, n + 2) === "\n\n")) breaks = [];
    let start = 0, delay = 0;
    for (const end of [...breaks, content.length]) {
      const bubble = document.createElement("div");
      bubble.className = "bubble";
      renderContent(bubble, content.slice(start, end), role === "assistant");
      if (arrival && breaks.length) {
        bubble.classList.add(arrival);
        bubble.style.setProperty("--beat", delay + "ms");
        // Streamed text stays readable. Only newly delivered blocks can fade in.
        delay += arrival === "streamed" ? 85 : Math.min(360, 145 + (end - start) * 5);
      }
      article.append(bubble);
      start = end + 2;
    }
    appendAttachments(article, attachments);
    if (role === "assistant" && (model || memories.length || usage || stats)) {
      replyDetails(article, label, state.currentId, { model, memories, usage, stats }, reviewCandidates);
    }
    target.append(article);
    if (target === elements.messages) elements.messages.scrollTop = elements.messages.scrollHeight;
    return article;
  }

  return addMessage;
}
