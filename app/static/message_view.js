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

function sourceDetails(stats, article, chat) {
  const parts = [];
  for (const part of stats.parts || []) {
    if (part.error) {
      const notice = document.createElement("small");
      notice.textContent = `已跳过 ${part.label}（${part.error}）`;
      article.append(notice);
    } else if (part.sources.length) {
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
  article.append(details);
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

export function initMessageView({ elements, appendAttachments, state, reviewCandidates }) {
  function addMessage(role, content, {memories = [], model = "", target = elements.messages, attachments = [], usage, stats} = {}) {
    elements.emptyState.hidden = true;
    const article = document.createElement("article");
    article.className = `message ${role}`;
    const label = document.createElement("div");
    label.className = "message-label";
    label.textContent = role === "user" ? "小猪" : `Casper${model ? ` · ${model}` : ""}`;
    const bubble = document.createElement("div");
    bubble.className = "bubble";
    renderContent(bubble, content, role === "assistant");
    article.append(label, bubble);
    appendAttachments(article, attachments);
    if (memories.length) {
      const used = document.createElement("div");
      used.className = "used-memory";
      const source = stats?.semantic_recall ? "本轮参考（含语义召回）" : "本轮参考";
      used.textContent = `${source}：${memories.map((item) => item.title).join("、")}`;
      article.append(used);
    }
    if (stats?.proposed_memory) {
      const review = document.createElement("button");
      review.className = "pill";
      review.textContent = `本轮提议 · ${stats.proposed_memory} · 查看候选`;
      review.onclick = reviewCandidates;
      article.append(review);
    }
    if (stats) sourceDetails(stats, article, state.currentId);
    if (stats?.worker_usage) {
      const worker = document.createElement("div");
      worker.className = "used-memory";
      worker.textContent = "委派 · " + formatUsage({ ...stats.worker_usage, provider: "codex-cli" });
      article.append(worker);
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
        details.append(summary, `小家组装的基础文本约 ${stats.estimated_text_tokens} / ${stats.text_token_budget} Token${over} · 系统含核心记忆 ${stats.system_tokens} · 对话含本轮 ${stats.history_tokens} · 参考资料 ${stats.reference_tokens} · 裁去旧消息 ${stats.history_messages_omitted} 条。估算不含图片、补查、监工追加内容及 Codex 内部上下文。用量来自 ${usage.requests} 次模型回报。`);
        for (const part of stats.parts || []) {
          if (!part.error) details.append(` · ${part.label} 约 ${part.tokens} Token`);
        }
        badge.replaceChildren(details);
      }
      article.append(badge);
    }
    target.append(article);
    if (target === elements.messages) elements.messages.scrollTop = elements.messages.scrollHeight;
    return article;
  }

  return addMessage;
}
