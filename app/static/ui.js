const fragment = new URLSearchParams(window.location.hash.slice(1));
const bootToken = fragment.get("app_token");
if (bootToken) {
  localStorage.setItem("casper-app-token", bootToken);
  history.replaceState(null, "", `${location.pathname}${location.search}`);
}

let appToken = bootToken || localStorage.getItem("casper-app-token") || "";
export const $ = (selector) => document.querySelector(selector);

export async function api(path, options = {}) {
  const { responseType, ...requestOptions } = options;
  const headers = { ...(options.headers || {}) };
  if (appToken) headers.Authorization = `Bearer ${appToken}`;
  if (options.body && !(options.body instanceof FormData)) headers["Content-Type"] = "application/json";
  const sentToken = appToken;
  const response = await fetch(path, { ...requestOptions, headers });
  if (response.status === 401) {
    if (sentToken !== appToken) return api(path, options);
    const token = prompt("请输入 Casper 小家的应用令牌");
    if (token) {
      appToken = token;
      localStorage.setItem("casper-app-token", token);
      return api(path, options);
    }
  }
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(detail.detail || `请求失败：${response.status}`);
  }
  return responseType === "blob" ? response.blob() : response.json();
}

export function toast(message) {
  $("#toast").textContent = message;
  $("#toast").classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => $("#toast").classList.remove("show"), 2600);
}

export function historyButton(label, load) {
  const button = document.createElement("button");
  button.className = "ghost history-more";
  button.textContent = label;
  button.addEventListener("click", async () => {
    button.disabled = true;
    try { await load(button); }
    catch (error) { toast(error.message); }
    finally { button.disabled = false; }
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
