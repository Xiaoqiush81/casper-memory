import { collaboration, prepareProjects } from "./channel_ui.js";
import { showPeople } from "./people.js?v=151";
import { clearSpace, showSpace, updateSpace } from "./space_panel.js?v=151";
import { $, api, button, el } from "./ui.js";
import { panel, loadSection } from "./panels.js?v=79";

import { showBots } from "./bots.js?v=152";

import { startConsole, stopConsole } from "./log_console.js?v=152";
const sheet = $("#channelSheet");
const base = "/api/channels/qq";
for (const input of sheet.querySelectorAll(".file-picker input")) {
  const caption = input.parentElement.querySelector("small");
  const empty = caption.textContent;
  if (input.form) input.addEventListener("change", () => { caption.textContent = input.files[0]?.name || empty; });
  input.form?.addEventListener("reset", () => { caption.textContent = empty; });
}
const when = ts => ts ? new Date(ts * 1000).toLocaleString() : "暂无";
const feedback = text => { $("#qqFeedback").textContent = text; };
let timer, snapshotRead;
const form = $("#qqEdit"), history = $("#qqHistory");
let editing, scene, projects = [], capabilities, readCollaboration;
function edit(person, kind) {
  editing = person;
  $("#qqRemove").hidden = !person || person.owner;
  scene = kind;
  memoryRead?.abort();
  history.hidden = true;
  closeDirectory();
  if (directory) directory.hidden=!!person;
  form.reset();
  const fields = form.elements;
  const owner=!!person?.owner;
  for (const key of ["alias","note","enabled","media","files","remember","days"]) {
    fields[key].parentElement.hidden=owner;
    fields[key].disabled=owner;
  }
  const activityBox = $("#qqActivityDetails");
  const advancedBox = $("#qqAdvanced");
  const ownerToggleRow = $("#qqOwnerActivityToggle");
  const ownerToggleHint = $("#qqOwnerActivityHint");
  const ownerMaster = fields.owner_activity;
  ownerToggleRow.hidden = ownerToggleHint.hidden = !owner;
  advancedBox.hidden = owner;
  advancedBox.open = false;
  activityBox.open = owner;
  if (fields.space_reader) fields.space_reader.closest("label").hidden = owner || kind !== "friend";
  if (fields.space) {
    fields.space.closest("label").hidden = kind === "group";
    fields.space.value = person?.options.space || "off";
  }
  fields.peer.disabled = !!person;
  fields.peer.parentElement.hidden = !!person;
  const host = $("#qqWorkspace");
  host.hidden = owner;
  if (person?.linked) {
    readCollaboration = null;
    host.replaceChildren(el("small", "此好友已关联到下方「跨平台联系人」，请在下方卡片统一编辑。"));
  } else {
    readCollaboration = owner ? null : collaboration(host, person?.options || {}, projects, kind === "group");
  }
  for (const field of [fields.sync_card, fields.ambient, fields.trigger]) {
    if (field) field.closest("label").hidden = kind !== "group";
  }
  $("#qqTriggerHint").hidden = kind !== "group";
  $("#qqEditTitle").textContent = owner ? "QQ 主号自主活动" : (person ? "编辑" : "添加") + (kind === "group" ? "群聊" : "好友");
  const values = {
    daily: 0, days: 30, remember: true, media: true, files: true, idle: 180, start: 9, end: 21, wait_reply: true,
    enabled: !person, ...person, ...person?.options,
  };
  for (const key of Object.keys(values)) {
    const input = fields.namedItem(key);
    if (!input) continue;
    if (input.type === "checkbox") input.checked = !!values[key];
    else input.value = values[key];
  }
  if (owner && ownerMaster) {
    const syncOwnerActivity = () => {
      const on = ownerMaster.checked;
      activityBox.hidden = !on;
      if (!on) {
        fields.proactive.checked = false;
        fields.auto_space.checked = false;
      } else if (!fields.proactive.checked && !fields.auto_space.checked) {
        fields.proactive.checked = true;
      }
    };
    ownerMaster.checked = !!(values.proactive || values.auto_space);
    ownerMaster.onchange = syncOwnerActivity;
    syncOwnerActivity();
  } else {
    activityBox.hidden = true;
  }
  for(const field of [fields.trigger,fields.space]) field?.dispatchEvent(new Event("change"));
  form.hidden = false;
  form.scrollIntoView({block:"start"});
}
form.elements.trigger?.addEventListener("change",()=>{
  const fields=form.elements;
  const silent=scene==="group" && ["observe","glance"].includes(fields.trigger.value);
  $("#qqGlanceHint").hidden=scene!=="group" || fields.trigger.value!=="glance";
  fields.proactive.disabled=silent;
  if(silent) fields.proactive.checked=false;
});
$("#qqAdd").onclick = () => edit(null,"friend");
$("#qqGroup").onclick = () => edit(null,"group");
const directory = $("#qqDirectory");
let directoryRead;
function closeDirectory(){
  directoryRead?.abort();
  if (!directory) return;
  directory.open=false;
  const search=directory.querySelector("input");
  search.value="";
  search.oninput=null;
  directory.querySelector("div").replaceChildren();
}
directory?.querySelector("input").addEventListener("keydown",event=>{
  if (event.key==="Enter") event.preventDefault();
});
if (directory) directory.ontoggle=async()=>{
  if (!directory.open || editing) return closeDirectory();
  const request=directoryRead=new AbortController();
  const results=directory.querySelector("div"), search=directory.querySelector("input");
  results.textContent="正在读取…";
  try {
    const people=await api(base+"/directory/"+scene,{signal:request.signal,cache:"no-store"});
    if (request.signal.aborted) return;
    function render(){
      const query=search.value.trim().toLowerCase();
      const matches=people.filter(p=>p.peer.includes(query)||p.alias.toLowerCase().includes(query));
      results.replaceChildren(...matches.slice(0,30).map(p=>button((p.alias||"未备注")+" · "+p.peer,()=>{
        form.elements.peer.value=p.peer;
        form.elements.alias.value=p.alias;
        form.elements.enabled.checked=false;
        readCollaboration = collaboration($("#qqWorkspace"), {}, projects, scene === "group", capabilities.guest_outputs && capabilities.max_files);
        closeDirectory();
      })));
      if (!matches.length) results.textContent="没有匹配的未添加对象";
      if (matches.length>30) results.append(el("small","只显示前 30 项，请继续筛选"));
    }
    search.oninput=render;
    render();
  } catch(e){if(!request.signal.aborted) results.textContent=e.message;}
};
$("#qqRemove").onclick = async () => {
  const c = editing;
  if (!c || c.owner || !confirm("删除「"+c.alias+"」的 QQ 登记、权限和本地聊天记忆？不会删 QQ 好友、退出群聊或删除其他平台的登记。")) return;
  try {
    await api(base+"/contacts/"+c.id,{method:"DELETE"});
    if (editing === c) form.hidden = true;
    await refresh(true);
    feedback("已删除 QQ 登记");
  } catch(e) {feedback(e.message);}
};
$("#qqCancel").onclick = () => {closeDirectory();form.hidden=true;};
form.onsubmit = async event => {
  event.preventDefault();
  const input = form.elements;
  if (editing?.options.remember && !input.remember.checked && !confirm("关闭记忆会清除这个会话的本地记录，继续吗？")) return;
  const trigger = input.trigger?.value || "mention";
  const values = { ...editing?.options, trigger: scene === "group" ? trigger : "mention", propose_space: false };
  for (const key of ["alias", "note", "daily", "days", "idle", "start", "end", "enabled", "remember", "proactive", "wait_reply", "files", "media"]) {
    const node = input.namedItem(key);
    if (!node) continue;
    values[key] = node.type === "checkbox" ? node.checked : node.type === "number" ? Number(node.value) : node.value.trim();
  }
  if (!editing?.owner) values.proactive = false;
  if (input.auto_space) {
    values.auto_space = !!editing?.owner && input.auto_space.checked;
    values.space_reader = !editing?.owner && scene === "friend" && input.space_reader.checked;
  }
  if (input.space) values.space = scene === "friend" ? input.space.value : "off";
  values.sync_card = scene === "group" && input.sync_card.checked;
  values.ambient = scene === "group" && input.remember.checked && input.ambient.checked;
  if (readCollaboration) {
    const permissions = readCollaboration();
    if (!permissions) return;
    Object.assign(values, permissions);
  }
  if (!editing) Object.assign(values, { scene, peer: input.peer.value.trim() });
  const submit = form.querySelector(".primary");
  submit.disabled = true;
  const contact = editing, controls = readCollaboration;
  try {
    await prepareProjects(values, projects, submit);
    if (contact !== editing || controls !== readCollaboration || form.hidden) return;
    await api(editing?.owner ? base+"/owner/activity" : base+"/contacts"+(editing?"/"+editing.id:""),{method:editing?"PUT":"POST",body:JSON.stringify(values)});
    closeDirectory();
    form.hidden = true;
    await refresh(true);
    feedback(editing?.owner || values.enabled ? "已保存" : "已登记，聊天仍暂停。编辑并开启「允许小家回应」后才能接收任务。");
  } catch(e) {feedback(e.message);} finally {submit.disabled=false;}
};
let memoryRead;
async function showHistory(c) {
  const url=base+"/contacts/"+c.id;
  const request=memoryRead=new AbortController();
  const close=()=>{request.abort();history.hidden=true;history.replaceChildren();};
  history.hidden=false;
  history.textContent="正在读取…";
  history.scrollIntoView({block:"start"});
  try {
    const [rows,notes]=await Promise.all(["history","notes"].map(name=>api(url+"/"+name,{signal:request.signal})));
    if (request!==memoryRead || request.signal.aborted) return;
    const saved=new Map(notes.map(n=>[n.id,n]));
    const group=c.scene==="group";
    function entry(r) {
      const box=el("details"), n=saved.get(r.id);
      const who=group ? (n?.member ? "群成员 "+n.member : "本群") : "好友";
      box.append(el("summary",n ? who+" · "+n.note : (r.suggestion?"候选 · ":"")+r.speaker+" · "+r.body.slice(0,60)),
        el("small",when(r.created)),el("p",r.body));
      if (r.speaker==="Casper") return box;
      const text=el("textarea"), shared=el("input");
      text.maxLength=320;
      text.rows=3;
      text.placeholder="写下已确认的事实或偏好";
      text.value=n?.note || r.suggestion || "";
      if(!n && r.suggestion) box.append(el("small","本地提取的原话，确认后才会记住。请核对说话人和语境。"));
      shared.type="checkbox";
      shared.checked=n?.member==="";
      box.append(text);
      if(group){
        const label=el("label");
        label.append(shared,"全群共用（默认只在该成员发言时带入）");
        box.append(label);
      }
      async function save(value){
        try{
          await api(url+"/notes/"+r.id,{method:"PUT",body:JSON.stringify({text:value,shared:shared.checked,revision:r.revision})});
          if(request===memoryRead && !request.signal.aborted) await showHistory(c);
        }catch(e){
          if(request!==memoryRead || request.signal.aborted) return;
          feedback(e.message);
          if(e.status===409) await showHistory(c);
        }
      }
      box.append(button(n?"更新记忆":"确认记住",()=>text.value.trim()?save(text.value.trim()):text.focus()));
      if(n) box.append(button("忘记这条",()=>save("")));
      return box;
    }
    history.replaceChildren(el("strong",c.alias+" · 已确认 "+notes.length+" 条"), button("收起",close),
      el("small","只在这里使用。随原消息撤回、清除或到期一起删除。最多 64 条。"),
      ...notes.map(entry),el("strong","最近消息 · 点开整理"),
      ...rows.reverse().filter(r=>!saved.has(r.id)).map(entry),
      button("清除本地记录",async()=>{
        if (!confirm("清除 "+c.alias+" 的对话和已确认记忆？")) return;
        try {await api(url+"/history",{method:"DELETE"}); if(request===memoryRead)close();}
        catch(e) {feedback(e.message);}
      }));
  } catch(e) {if(request===memoryRead && !request.signal.aborted)history.textContent=e.message;}
}
function contacts(data) {
  const peers = $("#qqPeers");
  peers.replaceChildren();
  projects = data.workspaces;
  capabilities = data.capabilities;
  $("#qqAdd").disabled = false;
  for (const c of data.contacts) {
    const card = el("article",null,"qqCard");
    card.append(el("strong",c.alias + " · 尾号 " + c.suffix),el("small",c.owner ? "主号私聊" : c.note));
    if (c.usage.rounds) {
      const stats = el("details");
      stats.append(el("summary", "今天聊天 " + c.usage.rounds + " 轮，查看用量"));
      card.append(stats);
      const {inputs,cached,outputs,greetings,sent,failed}=c.usage;
      stats.append(el("small","已发送 "+sent+" · 失败 "+failed+
        (c.owner?" · 主动问候 "+greetings+" 次":"")));
      stats.append(el("small","输入 "+(inputs ?? "—")+" · 输出 "+(outputs ?? "—")+
        (inputs && cached!=null?" · 缓存 "+Math.round(cached/inputs*100)+"%":"")));
    }
    if (c.owner) {
      const anyActive = !!(c.options.proactive || c.options.auto_space || c.options.propose_space);
      const details = [c.options.proactive && "私聊问候", c.options.auto_space && "逛空间", c.options.propose_space && "写草稿"].filter(Boolean);
      card.append(el("small", anyActive ? "自主活动已开启 · " + details.join("、") : "自主活动已关闭"),
        button("自主活动设置",()=>edit(c,c.scene)));
    }
    if (!c.owner) {
      const mode = {observe:"仅统计，不回复",glance:"空闲看看，群里不回复"}[c.options.trigger];
      card.append(el("small",(c.scene==="group"?"群聊":"好友") + " · " + (c.enabled ? mode || "可以聊天" : "已暂停")));
      if (c.options.trigger==="glance" && c.observation) card.append(el("small","累计收到 "+c.observation.seen+" 条群消息"));
      if(c.options.trigger==="observe" && c.observation) card.append(el("small",
        "观察累计 "+c.observation.seen+" 条 · 符合参与条件 "+c.observation.interested+" 条"));
      if (c.scene==="friend" && c.enabled) card.append(el("small", c.options.trusted
        ? "可信协作者 · " + (c.options.workspace ? [c.options.workspace, ...(c.options.extra_workspaces || [])].join("、") : "全开本机与 GitHub")
        : "普通好友"));
      const tools=el("div",null,"qqActions");
      tools.append(button("编辑",()=>edit(c,c.scene)),button("记忆",()=>showHistory(c)));
      card.append(tools);
      if(c.scene==="group" && c.enabled) {
        const details=el("details"),name=el("input");
        name.maxLength=24;
        name.placeholder="仅修改小号在本群的名片";
        details.append(el("summary","本群名片"+(c.options.sync_card?" · 跟随昵称":" · 手动")),name,
          button("应用名片",async()=>{
            const value=name.value.trim();
            if(!value || !confirm("把小号在 "+c.alias+" 的群名片改为「"+value+"」？")) return;
            try{
              await api(base+"/contacts/"+c.id+"/card",{method:"POST",body:JSON.stringify({card:value})});
              feedback("已从 QQ 核对群名片");
            }catch(e){feedback(e.message);}
          }));
        card.append(details);
      }
    }
    if (c.enabled && (c.owner || c.options.media || c.options.files)) {
      const upload=el("input");
      upload.type="file";
      upload.hidden=true;
      upload.accept=[...(c.owner||c.options.media?[".png",".jpg",".jpeg",".webp",".mp3",".wav",".m4a",".ogg"]:[]),
        ...(c.owner||c.options.files?[".md",".txt",".csv",".json",".mp4"]:[])].join(",");
      upload.multiple=true;
      const send=button("发送附件",()=>upload.click());
      upload.onchange=async()=>{
        const files=Array.from(upload.files);
        upload.value="";
        if (!files.length || send.disabled) return;
        if (files.length>capabilities.max_files) return feedback("一次最多选 "+capabilities.max_files+" 个附件");
        if (files.some(f=>!f.size || f.size>16*1024*1024)) return feedback("每个附件需非空且不超过 16 MB");
        if (!confirm("发给 "+c.alias+"（尾号 "+c.suffix+"）？\n"+files.map(f=>f.name).join("\n"))) return;
        send.disabled=true;
        let done=0;
        try {
          for (const file of files) {
            send.textContent="发送中 "+(done+1)+"/"+files.length;
            const body=new FormData();
            body.append("file",file);
            await api(base+"/contacts/"+c.id+"/upload",{method:"POST",body});
            done++;
          }
          feedback("QQ 已接收 "+done+" 个附件");
        } catch(e) {
          feedback("已接收 "+done+" 个，第 "+(done+1)+" 个请先核对，后续已停发。"+e.message);
        } finally {send.disabled=false;send.textContent="发送附件";}
      };
      card.append(upload,send);
    }
    peers.append(card);
  }
  if (!data.contacts.length) peers.append(el("small","尚未绑定 QQ 会话"));
  $("#qqAccount").replaceChildren(el("p","主号的电脑权限 · "+({"workspace-write":"工作区读写","read-only":"只读",disabled:"关闭"}[data.mode])),
    el("small","最近核对账号 · "+when(data.checked)),el("small","在「日志」里查看最近 30 天的运行情况。"));
}
async function refresh(full=false) {
  if (!sheet.open || document.hidden || !hasQQ) return;
  clearTimeout(timer);
  snapshotRead?.abort();
  const request = snapshotRead = new AbortController();
  try {
    const data = await api(base,{signal:request.signal});
    if (request.signal.aborted) return;
    updateSpace(data.contacts);
    rhythm(data);
    const status=$("#qqSpaceStatus");
    if(status) {
      const owner=data.contacts.find(c=>c.owner);
      const today={pending:"决定中或已中断",skipped:"上次没有发帖或互动",failed:"未完成，请核对",unknown:"上次操作待核对",
        accepted:"QQ 已受理上次操作",confirmed:"已核对历史发布"}[data.space_today];
      status.textContent="自主空间活动 · "+(owner?.options.auto_space?"已开启":"已关闭")+
        (today?" · "+today:"")+" · 在主号的私聊问候与空间设置里调整";
    }
    if (data.matched===false) {closeDirectory();clearSpace();}
    const health=$("#qqHealth");
    const state=!data.enabled ? "已停用" : !data.listening ? "已手动断开" :
      data.matched===false ? "账号不匹配" : !data.connected ? "等待小号接入" :
      data.matched ? "已连接 · 账号已核对" : "正在核对账号";
    health.replaceChildren(el("strong",state),el("small","排队 "+data.queued+" · 处理中 "+data.busy+" · 最近确认 "+when(data.last)));
    if(data.enabled) {
      const actions=el("div",null,"qqActions");
      const connectButton=connect=>button(connect?(data.auto_attach?"一键连接小号":"连接小家"):"断开小家",async event=>{
        const toggle=event.currentTarget;
        toggle.disabled=true;
        try{
          await api(base+"/connection",{method:"PUT",body:JSON.stringify({connect})});
          feedback("");
          closeDirectory();
          clearSpace();
          await refresh();
        }catch(e){toggle.disabled=false;health.append(el("small",e.message));}
      });
      if (data.auto_attach && !data.connected && data.listening) actions.append(connectButton(true));
      actions.append(connectButton(!data.listening));
      health.append(el("small",data.listening?"掉线后自动重连。断开只暂停收发。":"已暂停收发和主动联系。重启后仍保持断开。"));
      if(!data.connected && data.background && data.listening) {
        if(data.background==="running"){
          health.append(el("small",data.auto_attach ? data.connection_hint || "正在自动接入绑定的小号…" : "请在电脑上登录小号，再用 SnowLuma 接入。"));
        }else if(data.background==="starting"){
          health.append(el("small","后台正在启动…"));
        }else if(!data.auto_attach){
          actions.append(button("启动后台",async event=>{
            event.currentTarget.disabled=true;
            try{await api(base+"/background/start",{method:"POST"});await refresh();}
            catch(e){health.append(el("small",e.message));}
          }));
        }
      }
      health.append(actions);
    }
    if (full || !$("#qqPeers").childElementCount) contacts(data);
  } catch(e) { if (!request.signal.aborted) $("#qqHealth").textContent = e.message; }
  finally { if (!request.signal.aborted && sheet.open && !document.hidden) timer=setTimeout(refresh,10000); }
}
function stop() {
  stopConsole();
  clearTimeout(timer);
  snapshotRead?.abort();
  snapshotRead = timer = null;
}
// An already-open PWA may still have the previous shell after a worker update.
import { stickerShelf } from "./stickers.js?v=151";
if($("#qqStickers")) stickerShelf(feedback);
const controls=$("#qqControls");
let preferences, ownerContact;
function rhythm(data) {
  if(!controls) return;
  ownerContact=data.contacts.find(c=>c.owner);
  const o=ownerContact?.options;
  $("#qqSchedule").disabled=!o;
  const hours=o?.start===0 && o?.end===24?"全天":(o?.start??9)+" 点到 "+(o?.end??21)+" 点";
  const anyActive = !!(o?.proactive || o?.auto_space || o?.propose_space);
  $("#qqRhythm").textContent=o ? (anyActive ? hours+" · "+(o.proactive?"空闲 "+o.idle+" 分钟后可问候":"不发私聊问候")+" · "+(o.auto_space?"会逛空间":"不逛空间") : "自主活动已关闭"):"主号未绑定";
  const usage=data.space_usage||{};
  $("#qqSpaceCount").textContent="今天活动 "+(usage.attempts||0)+" 次 · 互动 "+(usage.interactions||0)+" 次 · 发帖 "+(usage.writes||0)+" 条";
}
async function loadPreferences() {
  if(preferences) return;
  try {
    const opts=await api(base+"/controls");
    if(!sheet.open || preferences) return;
    preferences=opts;
    for(const [key,value] of Object.entries(opts)) {
      const field=controls.elements.namedItem(key);
      if(field) field[field.type==="checkbox"?"checked":"value"]=value;
    }
    controls.querySelector("fieldset").disabled=false;
    controls.elements.audience.dispatchEvent(new Event("change"));
  } catch(error) {feedback(error.message);}
}
if(controls) {
  $("#qqSchedule").onclick=()=>{select("联系人");edit(ownerContact,"friend");};
  $("#qqAllDay").onclick=()=>{form.elements.start.value=0;form.elements.end.value=24;};
  controls.onsubmit=async event=>{
    event.preventDefault();
    if(!preferences) return;
    const value={...preferences};
    for(const node of controls.elements) {
      if(node.name) value[node.name]=node.type==="checkbox"?node.checked:node.type==="number"?Number(node.value):node.value.trim();
    }
    const fields=controls.querySelector("fieldset");
    fields.disabled=true;
    try {
      preferences=await api(base+"/controls",{method:"PUT",body:JSON.stringify(value)});
      feedback("偏好已保存");
    } catch(error) {feedback(error.message);}
    finally {fields.disabled=false;}
  };
}
const tasks = $("#ownerTasks"), results = $("#ownerResults");
function readTasks() {
  results.replaceChildren();
  if (!tasks.open) return;
  loadSection(results, "主号任务", () => api("/api/channels/people/tasks", {cache:"no-store"}), rows => {
    if (!rows.length) results.append(el("small","已绑定的主号私聊里还没有委派。"));
    for (const row of rows) {
      const title = row.channel + " · " + new Date(row.arrived * 1000).toLocaleString() + " · " + row.status;
      if (!row.result) {
        results.append(el("p",title));
        continue;
      }
      const item = el("details"), report = el("p",row.result);
      report.style.whiteSpace = "pre-wrap";
      item.append(el("summary",title),report);
      results.append(item);
    }
  });
}
tasks.ontoggle = readTasks;
$("#refreshTasks").onclick = readTasks;

const hasQQ = $("#openChannels").dataset.qq !== "false";
const tabs = hasQQ ? ["联系人", "渠道设置", "空间", "日志"] : ["联系人", "渠道设置", "日志"];
if (hasQQ && $("#qqSpace")) {
  $("#qqSpaceRefresh").onclick = () => showSpace();
}
const botList = $("#botList");
if (botList) {
  $("#refreshBots").onclick = () => showBots(botList);
}
if (!hasQQ) {
  for (const id of ["#qqHealth", "#qqAccount", "#qqControls", "#qqStickers", "#qqPeers", "#qqAdd", "#qqGroup"]) {
    const node = $(id);
    if (node) node.hidden = true;
  }
}
const select = panel(sheet, tabs, name => {
  if (name === "日志") {
    stop();
    startConsole();
  } else {
    stopConsole();
    if (hasQQ && !timer && !snapshotRead) refresh(true);
  }
  if (name === "联系人") {
    showPeople(document.getElementById("peopleList"));
  } else {
    closeDirectory();
  }
  if (name === "渠道设置") {
    if (hasQQ) loadPreferences();
    if (botList) showBots(botList);
  }
  if (name === "空间") showSpace();
  else clearSpace();
});
$("#closeChannels").onclick = () => sheet.close();
sheet.addEventListener("close",()=>{
  tasks.open = false;
  results.replaceChildren();
  stop();
  botList?.replaceChildren();
  $("#peopleList")?.replaceChildren();
  preferences=null;
  if(controls) controls.querySelector("fieldset").disabled=true;
  closeDirectory();
  clearSpace();
  memoryRead?.abort();
  history.replaceChildren();
  form.hidden = history.hidden = true;
});
document.addEventListener("visibilitychange",()=>{
  if (document.hidden) stop();
  else if (sheet.open && !$("#logPane").hidden) startConsole(true);
  else refresh();
});
export function openChannels(logs=false) {
  sheet.showModal();
  select(logs ? "日志" : tabs[0]);
  feedback("");
}
