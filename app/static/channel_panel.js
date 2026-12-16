import { el, button, collaboration, prepareProjects } from "./channel_ui.js?v=140";
import { clearSpace, showSpace, updateSpace } from "./space_panel.js?v=129";
import { $, api } from "./ui.js";
import { panel, loadSection } from "./panels.js?v=79";

import { showBots } from "./bots.js?v=140";

const sheet = $("#channelSheet"), filters = $("#qqFilters"), list = $("#qqEvents");
const base = "/api/channels/qq";
for (const input of sheet.querySelectorAll(".file-picker input")) {
  const caption = input.parentElement.querySelector("small");
  const empty = caption.textContent;
  if (input.form) input.addEventListener("change", () => { caption.textContent = input.files[0]?.name || empty; });
  input.form?.addEventListener("reset", () => { caption.textContent = empty; });
}
const labels = { draft:"留下草稿", skipped:"选择不回复", generating:"生成中", sending:"发送中", sent:"已确认", failed:"失败", unknown:"待核对" };
const seconds = ms => ms == null ? "未测" : (ms / 1000).toFixed(2) + " 秒";
const when = ts => ts ? new Date(ts * 1000).toLocaleString() : "暂无";
const feedback = text => { $("#qqFeedback").textContent = text; };
let timer, page, activeRead, snapshotRead;
async function copy(text) {
  if (!text) return feedback("先选择需要复制的记录");
  try { await navigator.clipboard.writeText(text); feedback("已复制诊断记录"); }
  catch { feedback("无法访问剪贴板，请展开详情后长按复制"); }
}
function timings(ms = {}) {
  const lines = [];
  function span(label, start, end) {
    if (start != null && end >= start) lines.push(label + " " + seconds(end - start));
  }
  span("排队", 0, ms.queue);
  span("准备上下文", ms.context, ms.prepared ?? ms.ready ?? ms.model);
  span("等待工作区", ms.prepared ?? ms.ready, ms.model);
  span("等待首字", ms.model, ms.first);
  if (ms.selected != null) {
    span("选择工具", ms.model, ms.selected);
    span("准备参数", ms.selected, ms.dispatch);
    span("执行工具", ms.dispatch, ms.receipt);
    span("组织回复", ms.receipt, ms.generated);
  } else {
    span("生成回复", ms.model, ms.generated);
  }
  span("保存回复", ms.generated, ms.saved);
  span("发送到首段确认", ms.saved ?? ms.generated, ms.first_ack);
  span("全部发送", ms.saved ?? ms.generated, ms.sent);
  return lines;
}

function record(row) {
  const box = el("article", null, "qqCard");
  const details = el("details");
  const heading = [row.alias,labels[row.state],seconds(row.ms?.sent ?? row.ms?.error)].join(" · ");
  const lines = [when(row.arrived), labels[row.state] + " · 已确认 " + row.parts + " 段",
    row.model, ["draft","skipped"].includes(row.state) ? "" : row.error, ...timings(row.ms)];
  for (const call of row.calls || []) {
    const {input_tokens:i, cached_input_tokens:c, output_tokens:o} = call;
    lines.push((call.kind === "worker" ? "派工" : "模型") + " · 输入 " + (i ?? "—") +
      " · 输出 " + (o ?? "—") + (i!=null && c!=null?" · 未缓存 "+Math.max(0,i-c):"") + " · 缓存 " + (i && c != null ? Math.round(100*c/i)+"%" : "未测"));
  }
  if (row.files) lines.push("附件已确认 " + row.files_confirmed + "/" + row.files + " 份");
  if (row.estimated) lines.push("本地文本估算 " + row.estimated + " tokens（不含模型自身开销）");
  if (row.omitted!=null) lines.push("最近窗口内省略 "+row.omitted+" 条"+(row.excerpt?"，另有 1 条保留首尾":""));
  if (row.plugins) lines.push("已用插件 " + Object.entries(row.plugins).filter(([,v])=>v==="included")
    .map(([k])=>({summary:"摘要",time:"时间",life:"生活"}[k])).join("、"));
  const text = lines.filter(Boolean).join("\n");
  details.append(el("summary",heading), el("pre",text), button("复制详情",()=>copy(text)));
  const label = el("label"), check = el("input");
  check.type = "checkbox";
  label.append(check,el("small",when(row.arrived)));
  box.append(label,details);
  return box;
}
let jobsRead;
async function jobs(){
  const host=$("#qqJobs");
  if (!sheet.open || document.hidden || !host || host.closest("section").hidden) return;
  jobsRead?.abort();
  const request=jobsRead=new AbortController();
  try {
    const data=await api(base+"/jobs",{signal:request.signal,cache:"no-store"});
    if(request.signal.aborted) return;
    host.hidden=!data.length;
    host.replaceChildren(...data.map(job=>{
      const card=el("article",null,"qqCard");
      const phase={queued:"消息排队",preparing:"准备委派",waiting:"等待工作区",running:"执行中",command:"已运行检查",changed:"已写入改动",review:"核对结果",git:"核对并交付 Git 改动"}[job.phase];
      card.append(el("strong",job.alias+" · "+phase),el("small",when(job.arrived)));
      if(["waiting","queued"].includes(job.phase)) card.append(button("取消等待",async e=>{
        if(!confirm("取消 "+job.alias+" 在 "+when(job.arrived)+" 发起的这条委派？")) return;
        e.currentTarget.disabled=true;
        try {
          await api(base+"/jobs/"+job.key,{method:"DELETE"});
          feedback("已取消等待，没有启动电脑任务。");
        } catch(error) {feedback(error.message);}
        await jobs();
      }));
      else card.append(el("small","已经交给电脑执行，关闭面板不会中止任务。"));
      return card;
    }));
  } catch(error) { if(!request.signal.aborted) feedback(error.message); }
}
async function events(before=0) {
  if(!before) jobs();
  activeRead?.abort();
  const request = activeRead = new AbortController();
  const params = new URLSearchParams(new FormData(filters));
  params.set("before",before);
  try {
    const result = await api(base+"/events?"+params,{signal:request.signal});
    if (request.signal.aborted) return;
    if (!before) list.replaceChildren();
    list.append(...result.items.map(record));
    if (!list.childElementCount) list.append(el("small","暂无符合条件的新记录。启用诊断后才会记录耗时。"));
    page = result.next;
    $("#qqMore").hidden = !page;
    feedback("");
  } catch (e) { if (!request.signal.aborted) feedback(e.message); }
}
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
  fields.idle.closest("details").open=owner;
  if (fields.auto_space) {
    fields.auto_space.closest("label").hidden=$("#qqAutoHint").hidden=!owner;
    fields.space_reader.closest("label").hidden=owner || kind!=="friend";
    fields.auto_space.onchange=()=>{ if(fields.auto_space.checked) fields.propose_space.checked=false; };
    fields.propose_space.onchange=()=>{ if(fields.propose_space.checked) fields.auto_space.checked=false; };
  }
  if (fields.propose_space) fields.propose_space.closest("label").hidden=$("#qqDraftHint").hidden=!owner;
  if(fields.space) {
    fields.space.closest("label").hidden=$("#qqSpaceHint").hidden=kind==="group";
    fields.space.value=person?.options.space || "off";
  }
  fields.peer.disabled = !!person;
  fields.peer.parentElement.hidden = !!person;
  const host = $("#qqWorkspace");
  host.hidden = owner;
  if (person?.linked) {
    readCollaboration = null;
    host.replaceChildren(button("在人物管理里设置身份、项目和模型", () => select("TG/DC")));
  } else {
    readCollaboration = owner ? null : collaboration(host, person?.options || {}, projects, kind === "group", capabilities.guest_outputs && capabilities.max_files);
  }
  for (const field of [fields.sync_card,fields.ambient,fields.trigger || fields.all]) {
    if(field) field.closest("label").hidden=kind!=="group";
  }
  $("#qqTriggerHint").hidden=kind!=="group";
  $("#qqEditTitle").textContent = owner ? "主号主动联系" : (person ? "编辑" : "登记") + (kind==="group" ? "群聊" : "好友");
  const values = {daily:30, days:30, remember:true, idle:180, start:9, end:21, wait_reply:true,
    ...person,...person?.options,all:person?.options.trigger==="all"};
  for (const key of Object.keys(values)) {
    const input = fields.namedItem(key);
    if (!input) continue;
    if (input.type==="checkbox") input.checked = !!values[key];
    else input.value = values[key];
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
  const trigger=input.trigger?.value || (input.all?.checked?"all":"mention");
  const values = {...editing?.options,trigger:scene==="group"?trigger:"mention"};
  for (const key of ["alias","note","daily","days","idle","start","end","enabled","remember","proactive","wait_reply","files","media"]) {
    const node=input.namedItem(key);
    values[key] = node.type==="checkbox" ? node.checked : node.type==="number" ? Number(node.value) : node.value.trim();
  }
  if(["observe","glance"].includes(values.trigger)) values.proactive=false;
  if(input.auto_space) {
    values.auto_space=!!editing?.owner && input.auto_space.checked;
    values.space_reader=!editing?.owner && scene==="friend" && input.space_reader.checked;
  }
  if(input.propose_space && editing?.owner) {
    values.propose_space=input.propose_space.checked;
    if(values.propose_space && !values.proactive) {
      if(!editing.options.propose_space) return feedback("先开启空闲后主动问候，才有写草稿的机会。");
      values.propose_space=false;
    }
    if(editing.options.propose_space && !values.propose_space && !confirm("关闭后会清除尚未发布的草稿，确认吗？")) return;
  }
  if (input.space) values.space=scene==="friend"?input.space.value:"off";
  values.sync_card=scene==="group" && input.sync_card.checked;
  values.ambient=scene==="group" && input.remember.checked && input.ambient.checked;
  if (readCollaboration) {
    const permissions = readCollaboration();
    if (!permissions) return;
    Object.assign(values, permissions);
  }
  if (readCollaboration && values.workspace && values.enabled) {
    const names = [values.workspace, ...values.extra_workspaces];
    const previous = editing?.options;
    const allowed = [previous?.workspace, ...(previous?.extra_workspaces || [])];
    if ((!editing?.enabled || (values.trusted && !previous?.trusted) || names.some(name => !allowed.includes(name))) &&
        !confirm("确认对这位好友开放所选协作权限？\\n" + names.join("、"))) return;
  }
  if (!editing) Object.assign(values,{scene,peer:input.peer.value.trim()});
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
  const peers = $("#qqPeers"), select = filters.elements.contact;
  peers.replaceChildren();
  projects = data.workspaces;
  capabilities = data.capabilities;
  $("#qqAdd").disabled = false;
  select.replaceChildren(new Option("全部联系人","0"));
  for (const c of data.contacts) {
    select.add(new Option(c.alias,c.id));
    const card = el("article",null,"qqCard");
    card.append(el("strong",c.alias + " · 尾号 " + c.suffix),el("small",c.owner ? "主号私聊" : c.note));
    if (c.usage.rounds) {
      const {rounds,inputs,cached,outputs,greetings,sent,failed}=c.usage;
      card.append(el("small","今日尝试 "+rounds+" 轮 · 已确认 "+sent+" · 失败 "+failed+
        (c.owner?" · 主动问候 "+greetings+" 次":"")));
      card.append(el("small","输入 "+(inputs ?? "—")+" · 输出 "+(outputs ?? "—")+
        (inputs && cached!=null?" · 缓存 "+Math.round(cached/inputs*100)+"%":"")));
    }
    if (c.owner && c.options.auto_space) card.append(el("small","自主发空间 · 已开启"));
    if (c.owner) card.append(el("small",c.options.proactive?"私聊问候 · 已开启":"私聊问候 · 已关闭"),
      button("私聊问候与空间设置",()=>edit(c,c.scene)));
    if (!c.owner) {
      const mode = {observe:"仅统计，不回复",glance:"空闲看看，群里不回复"}[c.options.trigger];
      card.append(el("small",(c.scene==="group"?"群聊":"好友") + " · " + (c.enabled ? mode || "可以聊天" : "已暂停")));
      if (c.options.trigger==="glance" && c.observation) card.append(el("small","累计收到 "+c.observation.seen+" 条群消息"));
      if(c.options.trigger==="observe" && c.observation) card.append(el("small",
        "观察累计 "+c.observation.seen+" 条 · 符合参与条件 "+c.observation.interested+" 条"));
      if (c.scene==="friend" && c.enabled) card.append(el("small", c.options.workspace
        ? (c.options.trusted ? "可信协作者 · " : "原授权 · ") + [c.options.workspace, ...(c.options.extra_workspaces || [])].join("、") : "仅聊天，未开放电脑任务"));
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
      upload.accept=[...(c.owner||c.options.media?[".png",".jpg",".jpeg",".webp"]:[]),
        ...(c.owner||c.options.files?[".md",".txt",".csv",".json"]:[])].join(",");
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
  $("#qqAccount").replaceChildren(el("p","主号可发 /任务 查进度 · 电脑权限 · "+({"workspace-write":"工作区读写","read-only":"只读",disabled:"关闭"}[data.mode])),
    el("small","最近核对账号 · "+when(data.checked)),el("small","只显示近 30 天诊断，不含聊天正文。"));
}
async function refresh(full=false) {
  if (!sheet.open || document.hidden || $("#qqHealth").hidden) return;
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
      const today={pending:"决定中或已中断",skipped:"今天选择不发",failed:"未完成，请核对",unknown:"发布结果待核对",
        accepted:"QQ 已受理，可见范围请在 QQ 核对",confirmed:"已核对历史发布"}[data.space_today];
      status.textContent="自主说说 · "+(owner?.options.auto_space?"已开启":"已关闭")+
        (today?" · "+today:"")+" · 在主号的私聊问候与空间设置里调整";
    }
    if(data.queued || data.busy || $("#qqJobs")?.hidden===false) jobs();
    if (data.matched===false) {closeDirectory();clearSpace();}
    const health=$("#qqHealth");
    const state=!data.enabled ? "已停用" : !data.listening ? "已手动断开" :
      data.matched===false ? "账号不匹配" : !data.connected ? "等待小号接入" :
      data.matched ? "已连接 · 账号已核对" : "正在核对账号";
    health.replaceChildren(el("strong",state),el("small","排队 "+data.queued+" · 处理中 "+data.busy+" · 最近确认 "+when(data.last)));
    if(data.enabled) {
      const actions=el("div",null,"qqActions");
      const toggle=button(data.listening?"断开小家":"连接小家",async()=>{
        toggle.disabled=true;
        try{
          await api(base+"/connection",{method:"PUT",body:JSON.stringify({connect:!data.listening})});
          feedback("");
          closeDirectory();
          clearSpace();
          await refresh();
        }catch(e){toggle.disabled=false;health.append(el("small",e.message));}
      });
      actions.append(toggle);
      health.append(el("small",data.listening?"掉线自动重连。手动断开会暂停小家收发，不退出 QQ。":"已暂停收发和主动联系。重启后仍保持断开。"));
      if(!data.connected && data.background && data.listening) {
        if(data.background==="running"){
          health.append(el("small","后台已启动。请在电脑的 SnowLuma 中接入小号，随后小家会自动连接。"));
        }else if(data.background==="starting"){
          health.append(el("small","后台正在启动…"));
        }else{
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
function stopConsole() {
  jobsRead?.abort();
  activeRead?.abort();
}
function stop() {
  stopConsole();
  clearTimeout(timer);
  snapshotRead?.abort();
  snapshotRead = timer = null;
}
const looksUrl = base+"/looks";
async function looks() {
  const target=$("#qqLooks");
  try {
    const data=await api(looksUrl);
    target.replaceChildren();
    if (data.last) target.append(el("small","上次修改 · "+when(data.last.happened)+" · "+
      ({accepted:"已提交，资料待核对",confirmed:"文字资料已核对",unknown:"结果待核对"}[data.last.result])+
      " · 原昵称 "+data.last.previous_name));
    if(data.last?.previous_signature!=null) target.append(el("small","原签名 · "+(data.last.previous_signature||"空白")));
    for (const look of data.items) {
      const card=el("article",null,"qqCard");
      card.append(el("strong",look.nickname || "沿用昵称"),el("small",look.signature || "沿用签名"),
        el("small",look.enabled?"允许自动轮换":"仅手动"));
      if (look.nickname && data.groups?.length) card.append(el("small","同步群名片 · "+data.groups.join("、")));
      if (look.avatar) {
        const image = el("img");
        image.alt="头像预览";
        image.width=image.height=68;
        card.append(image);
        api("/api/attachments/"+look.avatar,{responseType:"blob"}).then(blob=>{
          const src=URL.createObjectURL(blob);
          image.onload=image.onerror=()=>URL.revokeObjectURL(src);
          image.src=src;
        }).catch(()=>{ image.alt="头像暂不可用"; });
      }
      async function change(remove) {
        if (!confirm(remove?"移除这套方案？":"确认将这套资料应用到当前 QQ 小号？")) return;
        try {
          await api(looksUrl+"/"+look.id+(remove?"":"/apply"),{method:remove?"DELETE":"POST"});
          await looks();
        } catch(e) {feedback(e.message);}
      }
      const actions=el("div",null,"qqActions");
      actions.append(button("移除",()=>change(true)),button("应用",()=>change(false)));
      card.append(actions);
      target.append(card);
    }
  } catch(e) {feedback(e.message);}
}
$("#qqLookForm").onsubmit=async event=>{
  event.preventDefault();
  const form=event.currentTarget, data=new FormData(form);
  if (!data.get("avatar")?.name) data.delete("avatar");
  try {
    await api(looksUrl,{method:"POST",body:data});
    form.reset();
    await looks();
    feedback("已保存方案");
  } catch(e) {feedback(e.message);}
};
// An already-open PWA may still have the previous shell after a worker update.
import { stickerShelf } from "./stickers.js?v=114";
if($("#qqStickers")) stickerShelf(feedback);
const controls=$("#qqControls");
let preferences, ownerContact;
function rhythm(data) {
  if(!controls) return;
  ownerContact=data.contacts.find(c=>c.owner);
  const o=ownerContact?.options;
  $("#qqSchedule").disabled=!o;
  const hours=o?.start===0 && o?.end===24?"全天":(o?.start??9)+" 点到 "+(o?.end??21)+" 点";
  $("#qqRhythm").textContent=o ? hours+" · "+(o.proactive?"空闲 "+o.idle+" 分钟后可以问候"+(o.wait_reply?"，等我回复":"，不用等我回复"):"私聊问候已关")+" · 说说"+(o.auto_space?"已开":"已关"):"主号未绑定";
  $("#qqSpaceCount").textContent="今天考虑了 "+(data.space_usage?.attempts||0)+" 次，提交了 "+(data.space_usage?.writes||0)+" 条";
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
    if(value.posts>value.decisions) return feedback("每天发布条数不能多于考虑次数。");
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
const tabs = hasQQ ? ["联系人","控制台","账号"] : [];
if (hasQQ && $("#qqSpace")) {
  $("#qqSpaceRefresh").onclick=()=>showSpace();
  tabs.push("空间");
}
if(hasQQ && controls) tabs.push("偏好");
const botList=$("#botList");
if(botList) {
  tabs.push("TG/DC");
  $("#refreshBots").onclick=()=>showBots(botList);
}
const select = panel(sheet,tabs,name=>{
  $("#qqHealth").hidden=$("#qqFeedback").hidden=name==="TG/DC";
  if(name==="TG/DC") {
    stop();
    showBots(botList);
  } else {
    if (name!=="控制台") stopConsole();
    botList?.replaceChildren();
    if (!timer && !snapshotRead) refresh(true);
  }
  if(name==="偏好") loadPreferences();
  if (name!=="联系人") closeDirectory();
  if (name==="空间") showSpace();
  else clearSpace();
  if (name==="控制台") events();
  if (name==="账号") looks();
});
filters.onsubmit = event => {event.preventDefault(); events();};
$("#qqMore").onclick = () => events(page);
$("#qqCopy").onclick = () => copy([...list.querySelectorAll("input:checked")].map(input=>input.closest("article").querySelector("pre").textContent).join("\n\n"));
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
document.addEventListener("visibilitychange",()=>document.hidden ? stop() : refresh());
export function openChannels() {
  sheet.showModal();
  select();
  feedback("");
}
