const tokenKey = "casper-app-token";
const bootToken = new URLSearchParams(location.hash.slice(1)).get("app_token");
if (bootToken) history.replaceState(null, "", location.pathname + location.search);

let savedToken = localStorage.getItem(tokenKey);
let session = { token: (bootToken || savedToken || "").trim() };
export const $ = (selector) => document.querySelector(selector);

export const effortNames = { none: "无", minimal: "极低", low: "低", medium: "中", high: "高", xhigh: "极高", max: "最大", ultra: "超强（Ultra）", persistent: "持续（Persistent）" };

export async function api(path, options = {}) {
  const { responseType, onDelta, ...requestOptions } = options;
  const headers = new Headers(options.headers);
  if (options.body && !(options.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const send = ({ token }) => {
    if (token) headers.set("Authorization", "Bearer " + token);
    else headers.delete("Authorization");
    const request = () => fetch(path, { ...requestOptions, headers });
    // A 525 can be transient between the edge and the tunnel. Never replay writes.
    return request().then(response => {
      if (response.status === 525 && (options.method || "GET").toUpperCase() === "GET") {
        return request();
      }
      return response;
    }).catch(error => {
      if (error.name === "AbortError") throw error;
      throw new Error(`【连接小家】${path.split("?")[0]} · ${error.message}，请检查网络和本机服务`);
    });
  };

  let sent = session;
  let response = await send(sent);
  if (response.status === 401) {
    // Late responses from the same batch share the choice, including cancellation.
    if (sent === session) {
      const token = prompt("请输入 Casper 小家的应用令牌")?.trim();
      session = { token };
    }
    if (session.token) {
      sent = session;
      response = await send(sent);
    }
    if (response.status === 401) {
      const message = session.token ? "应用令牌不正确，请刷新后重新输入" : "未登录，刷新后可重新输入口令";
      throw Object.assign(new Error(message), { status: 401 });
    }
  }
  if (response.ok && sent === session && sent.token && sent.token !== savedToken) {
    localStorage.setItem(tokenKey, sent.token);
    savedToken = sent.token;
  }
  if (response.status === 525) {
    const error = new Error("小家远程连接暂时失败（525），请稍后再试");
    error.status = 525;
    throw error;
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    const reason = Array.isArray(detail.detail)
      ? detail.detail.map(item => `${item.loc.slice(1).join(".")} · ${item.msg}`).join("，")
      : detail.detail;
    throw Object.assign(new Error(reason || `【请求失败】${path.split("?")[0]} · HTTP ${response.status}`), {status: response.status});
  }
  if (onDelta && response.headers.get("content-type")?.includes("application/x-ndjson")) {
    return readTurn(response.body, onDelta);
  }
  return responseType === "blob" ? response.blob() : response.json();
}

export function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
export function button(text, fn) {
  const node = el("button", text, "ghost");
  node.type = "button";
  node.onclick = fn;
  return node;
}

// Share only outstanding reads. Do not cache editable settings between visits.
let catalogRequest;
export function readCodexSettings() {
  catalogRequest ??= api("/api/codex-settings").finally(() => { catalogRequest = null; });
  return catalogRequest;
}

export function toast(message) {
  const notice = $("#toast");
  // A modal is above every body z-index. Keep its feedback in the same layer.
  const host = document.querySelector("dialog[open]") || document.body;
  if (notice.parentNode !== host) host.append(notice);
  notice.textContent = message;
  notice.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => notice.classList.remove("show"), 2600);
}

// The owning action handles errors; this helper only owns the control's lifetime.
export async function busyAction(button, action) {
  if (button.disabled) return;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  try { return await action(); }
  finally {
    button.disabled = false;
    button.removeAttribute("aria-busy");
  }
}

export function historyButton(label, load) {
  const button = document.createElement("button");
  button.className = "ghost history-more";
  button.textContent = label;
  button.addEventListener("click", async () => {
    try { await busyAction(button, () => load(button)); }
    catch (error) { toast(error.message); }
  });
  return button;
}

export function downloadJson(data, filename) {
  const blob = new Blob([`${JSON.stringify(data, null, 2)}\n`], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  link.click();
  URL.revokeObjectURL(link.href);
}

async function readTurn(body, onDelta) {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let pending = "";
  while (true) {
    const {value, done} = await reader.read();
    if (done) throw new Error("回复流中断，请重新打开对话查看结果");
    const lines = (pending + decoder.decode(value, {stream: true})).split("\n");
    pending = lines.pop();
    for (const line of lines) {
      if (!line) continue;
      const event = JSON.parse(line);
      if (event.error) throw new Error(event.error);
      if (event.result) return event.result;
      if (event.status) onDelta("", event.status);
      else onDelta(event.delta);
    }
  }
}
