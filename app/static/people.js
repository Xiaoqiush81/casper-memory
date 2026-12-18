import { api, button, el } from "./ui.js";
import { collaboration, prepareProjects } from "./channel_ui.js";

const base = "/api/channels/people";

function historyPanel(id, capabilities) {
  const box = el("details"), list = el("div", null, "personHistory");
  const older = button("更早的记录", () => load(older.value));
  box.append(el("summary", "查看各平台私聊记录"), list, older);
  async function load(before = "") {
    older.disabled = true;
    older.hidden = true;
    const status = el("small", "正在读取…");
    list.prepend(status);
    try {
      const data = await api(base + "/" + id + "/history?before=" + (before || 0), { cache: "no-store" });
      if (!list.contains(status)) return;
      status.replaceWith(...data.items.map(row => {
        const entry = el("article");
        const channel = capabilities[row.channel]?.name || row.channel;
        entry.append(el("small", channel + " · " + row.speaker + " · " + new Date(row.created * 1000).toLocaleString()),
          el("p", row.body));
        return entry;
      }));
      if (!list.childElementCount) list.append(el("small", "暂无保留的私聊记录。"));
      older.value = data.items[0]?.id || "";
      older.hidden = !data.more;
      if (!before) list.scrollTop = list.scrollHeight;
    } catch (error) { status.textContent = error.message; }
    finally { older.disabled = false; }
  }
  box.ontoggle = () => {
    list.replaceChildren();
    if (box.open) load();
  };
  return box;
}

function person(host, data, item = {}) {
  const box = el("details", null, "qqCard"), form = el("form", null, "botForm");
  const note = el("small");
  note.setAttribute("role", "status");
  const roleTag = item.trusted ? "可信协作者" : "好友";
  box.append(el("summary", item.id ? item.alias + " · " + roleTag + " · " + (item.enabled ? "已开启" : "已暂停") : "＋ 添加跨平台好友 / 协作者"), form);
  function field(container, title, value = "", type = "text") {
    const label = el("label", title), node = el("input");
    node.type = type;
    if (type === "checkbox") node.checked = value;
    else node.value = value;
    label.append(node);
    container.append(label);
    return node;
  }
  const alias = field(form, "称呼", item.alias);
  alias.required = true;
  const peers = data.channels.map(kind => {
    const input = field(form, kind === "qq" ? "QQ 号" : data.capabilities[kind].name + " 用户 ID", item.accounts?.[kind]);
    input.inputMode = "numeric";
    input.readOnly = !!input.value;
    input.pattern = "[1-9][0-9]{0,19}";
    return [kind, input];
  });
  const enabled = field(form, "允许私聊回复", item.id ? !!item.enabled : true, "checkbox");
  const controls = el("div", null, "collaboration");
  const readCollaboration = collaboration(controls, item, data.workspaces, false);
  form.append(controls);

  const more = el("details"), moreBody = el("div", null, "botForm");
  more.append(el("summary", "更多选项（背景、记录与附件）"), moreBody);
  const bio = field(moreBody, "背景介绍（选填）", item.note);
  const remember = field(moreBody, "记住聊天记录", item.remember ?? true, "checkbox");
  const shared = field(moreBody, "多平台共用最近聊天记录", !!item.shared, "checkbox");
  const days = field(moreBody, "记录保留天数", item.days ?? 30, "number");
  Object.assign(days, { min: 1, max: 365, required: true });
  const daily = field(moreBody, "每天最多聊几次（0 不限）", item.daily ?? 0, "number");
  Object.assign(daily, { min: 0, max: 500, required: true });
  const access = [];
  for (const [kind, peer] of peers) {
    if (kind === "qq") continue;
    const { name } = data.capabilities[kind];
    const hasSaved = Boolean(item.accounts?.[kind]);
    const media = field(moreBody, name + " · 允许图片和语音", hasSaved ? !!item.attachments?.[kind]?.media : true, "checkbox");
    const files = field(moreBody, name + " · 允许文本文件", hasSaved ? !!item.attachments?.[kind]?.files : true, "checkbox");
    const sync = () => { media.parentElement.hidden = files.parentElement.hidden = !peer.value.trim(); };
    peer.addEventListener("input", sync);
    sync();
    access.push([kind, media, files]);
  }
  if (item.id) moreBody.append(historyPanel(item.id, data.capabilities));
  const save = el("button", "保存", "primary");
  form.append(more, note, save);
  if (item.offline) {
    save.disabled = true;
    note.textContent = "关联平台未绑定，请先恢复主号绑定。";
  }
  if (item.id) {
    const actions = el("div", null, "qqActions");
    actions.append(
      button("暂停全部账号", async () => {
        try { await api(base + "/" + item.id, { method: "DELETE" }); await showPeople(host); }
        catch (error) { note.textContent = error.message; }
      }),
      button("删除人物", async () => {
        if (!confirm("删除「" + item.alias + "」在所有平台的登记和本地记录？不会删平台好友。")) return;
        try { await api(base + "/" + item.id + "/registration", { method: "DELETE" }); await showPeople(host, "已删除"); }
        catch (error) { note.textContent = error.message; }
      }),
    );
    form.append(actions);
  }
  form.onsubmit = async e => {
    e.preventDefault();
    const accounts = Object.fromEntries(peers.filter(([, n]) => n.value).map(([k, n]) => [k, n.value]));
    if (!Object.keys(accounts).length) { note.textContent = "至少填一个数字账号。"; return; }
    const permissions = readCollaboration();
    if (!permissions) return;
    save.disabled = true;
    try {
      const values = {
        id: item.id || "", alias: alias.value, note: bio.value,
        attachments: Object.fromEntries(access.filter(([k]) => accounts[k]).map(([k, m, f]) => [k, { media: m.checked, files: f.checked }])),
        accounts, enabled: enabled.checked, remember: remember.checked, shared: shared.checked,
        days: +days.value, daily: +daily.value, ...permissions,
      };
      await prepareProjects(values, data.workspaces, save);
      if (!form.isConnected) return;
      await api(base, { method: "PUT", body: JSON.stringify(values) });
      await showPeople(host, "已保存");
    } catch (error) { note.textContent = error.message; save.disabled = false; }
  };
  host.append(box);
}

export async function showPeople(host, message = "跨平台联系人（QQ / TG / DC）") {
  if (!host) return;
  const status = el("strong", message);
  host.replaceChildren(status);
  try {
    const data = await api(base, { cache: "no-store" });
    if (status.parentNode !== host) return;
    for (const item of data.people) person(host, data, item);
    if (data.channels.length) person(host, data);
  } catch (error) { status.textContent = error.message; }
}
