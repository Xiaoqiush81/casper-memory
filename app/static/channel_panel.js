import { $, api } from "./ui.js";
import { panel } from "./panels.js?v=79";

const sheet = $("#channelSheet"), filters = $("#qqFilters"), list = $("#qqEvents");
const base = "/api/channels/qq";
const labels = { generating:"生成中", sending:"发送中", sent:"已确认", failed:"失败", unknown:"待核对" };
const stages = { queue:"排队", context:"开始组装", model:"调用模型", ready:"模型就绪", first:"首字",
  completed:"模型结束", generated:"返回小家", saved:"回复入库", first_ack:"首段确认", sent:"全部确认", error:"异常" };
const seconds = ms => ms == null ? "未测" : (ms / 1000).toFixed(2) + " 秒";
const when = ts => ts ? new Date(ts * 1000).toLocaleString() : "暂无";
const feedback = text => { $("#qqFeedback").textContent = text; };
let timer, page, activeRead, snapshotRead;
function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function button(text, fn) {
  const node = el("button", text, "ghost");
  node.type = "button";
  node.onclick = fn;
  return node;
}
async function copy(text) {
  if (!text) return feedback("先选择需要复制的记录");
  try { await navigator.clipboard.writeText(text); feedback("已复制诊断记录"); }
  catch { feedback("无法访问剪贴板，请展开详情后长按复制"); }
}
function record(row) {
  const box = el("article", null, "qqCard");
  const details = el("details");
  const heading = [row.alias,labels[row.state],seconds(row.ms?.sent ?? row.ms?.error)].join(" · ");
  const lines = [when(row.arrived), labels[row.state] + " · 已确认 " + row.parts + " 段",
    row.model, row.error, ...Object.entries(row.ms || {}).map(([k,v]) => stages[k]+"  "+seconds(v))];
  for (const call of row.calls || []) {
    const {input_tokens:i, cached_input_tokens:c, output_tokens:o} = call;
    lines.push((call.kind === "worker" ? "派工" : "模型") + " · 输入 " + (i ?? "—") +
      " · 输出 " + (o ?? "—") + (i!=null && c!=null?" · 未缓存 "+Math.max(0,i-c):"") + " · 缓存 " + (i && c != null ? Math.round(100*c/i)+"%" : "未测"));
  }
  if (row.estimated) lines.push("本地文本估算 " + row.estimated + " tokens（不含模型自身开销）");
  if (row.omitted!=null) lines.push("最近窗口内省略 "+row.omitted+" 条"+(row.excerpt?"，另有 1 条保留首尾":""));
  const ms=row.ms || {};
  if (ms.ready!=null && ms.model>=ms.ready) lines.push("等待执行 "+seconds(ms.model-ms.ready));
  if (ms.generated!=null && ms.model!=null) lines.push("模型调用 "+seconds(ms.generated-ms.model));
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
async function events(before=0) {
  activeRead?.abort();
  activeRead = new AbortController();
  const params = new URLSearchParams(new FormData(filters));
  params.set("before",before);
  try {
    const result = await api(base+"/events?"+params,{signal:activeRead.signal});
    if (!before) list.replaceChildren();
    list.append(...result.items.map(record));
    if (!list.childElementCount) list.append(el("small","暂无符合条件的新记录。启用诊断后才会记录耗时。"));
    page = result.next;
    $("#qqMore").hidden = !page;
    feedback("");
  } catch (e) { if (e.name !== "AbortError") feedback(e.message); }
}
const form = $("#qqEdit"), history = $("#qqHistory");
let editing, scene;
function edit(person, kind) {
  editing = person;
  scene = kind;
  memoryRead?.abort();
  history.hidden = true;
  closeDirectory();
  if (directory) directory.hidden=!!person;
  form.reset();
  const fields = form.elements;
  const owner=!!person?.owner;
  for (const key of ["alias","note","enabled","media","files","remember","days","model"]) {
    fields[key].parentElement.hidden=owner;
    fields[key].disabled=owner;
  }
  fields.idle.closest("details").open=owner;
  fields.peer.disabled = !!person;
  fields.peer.parentElement.hidden = !!person;
  $("#qqWorkspace").hidden = $("#qqWorkspaceHint").hidden = kind==="group" || owner;
  fields.workspace.disabled = kind==="group" || owner;
  fields.sync_card.parentElement.hidden = fields.ambient.parentElement.hidden = fields.all.parentElement.hidden = $("#qqTriggerHint").hidden = kind !== "group";
  $("#qqEditTitle").textContent = owner ? "主号主动联系" : (person ? "编辑" : "添加") + (kind==="group" ? "群聊" : "好友");
  const values = {daily:30, days:30, remember:true, idle:180, start:9, end:21, wait_reply:true,
    ...person,...person?.options,all:person?.options.trigger==="all"};
  for (const key of Object.keys(values)) {
    const input = fields.namedItem(key);
    if (!input) continue;
    if (input.type==="checkbox") input.checked = !!values[key];
    else input.value = values[key];
  }
  fields.workspace.dispatchEvent(new Event("change"));
  form.hidden = false;
  form.scrollIntoView({block:"start"});
}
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
        form.elements.workspace.value="";
        closeDirectory();
      })));
      if (!matches.length) results.textContent="没有匹配的未添加对象";
      if (matches.length>30) results.append(el("small","只显示前 30 项，请继续筛选"));
    }
    search.oninput=render;
    render();
  } catch(e){if(!request.signal.aborted) results.textContent=e.message;}
};
$("#qqCancel").onclick = () => {closeDirectory();form.hidden=true;};
form.onsubmit = async event => {
  event.preventDefault();
  const input = form.elements;
  if (editing?.options.remember && !input.remember.checked && !confirm("关闭记忆会清除这个会话的本地记录，继续吗？")) return;
  const values = {...editing?.options,trigger:input.all.checked?"all":"mention"};
  for (const key of ["alias","note","model","daily","days","idle","start","end","enabled","remember","proactive","wait_reply","files","media"]) {
    const node=input.namedItem(key);
    values[key] = node.type==="checkbox" ? node.checked : node.type==="number" ? Number(node.value) : node.value.trim();
  }
  values.sync_card=scene==="group" && input.sync_card.checked;
  values.ambient=scene==="group" && input.remember.checked && input.ambient.checked;
  values.workspace=scene==="friend" && !editing?.owner ? input.workspace.value : "";
  if (values.workspace && values.workspace!==editing?.options.workspace &&
      !confirm("允许这位可信好友通过 /委派 在 "+values.workspace+" 运行本机开发命令？")) return;
  if (!editing) Object.assign(values,{scene,peer:input.peer.value.trim()});
  const submit = form.querySelector(".primary");
  submit.disabled = true;
  try {
    await api(editing?.owner ? base+"/owner/activity" : base+"/contacts"+(editing?"/"+editing.id:""),{method:editing?"PUT":"POST",body:JSON.stringify(values)});
    closeDirectory();
    form.hidden = true;
    await refresh(true);
    feedback("已保存");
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
      box.append(el("summary",n ? who+" · "+n.note : r.speaker+" · "+r.body.slice(0,60)),
        el("small",when(r.created)),el("p",r.body));
      if (r.speaker==="Casper") return box;
      const text=el("textarea"), shared=el("input");
      text.maxLength=320;
      text.rows=3;
      text.placeholder="写下已确认的事实或偏好";
      text.value=n?.note || "";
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
  form.elements.workspace.replaceChildren(new Option("禁止派工",""),...data.workspaces.map(k=>new Option(k,k)));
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
    if (c.owner) card.append(button(c.options.proactive?"主动联系 · 已开启":"主动联系 · 已关闭",()=>edit(c,c.scene)));
    if (!c.owner) {
      card.append(el("small",(c.scene==="group"?"群聊":"好友") + (c.enabled?" · 已开启":" · 已停用")));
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
      upload.onchange=async()=>{
        const file=upload.files[0];
        if (!file || !confirm("将 "+file.name+" 发送给 "+c.alias+"（尾号 "+c.suffix+"）？")) return;
        const formData=new FormData();
        formData.append("file",file);
        try { await api(base+"/contacts/"+c.id+"/upload",{method:"POST",body:formData});feedback("协议端已接收"); }
        catch(e) {feedback(e.message);} finally {upload.value="";}
      };
      card.append(upload,button("发送附件",()=>upload.click()));
    }
    peers.append(card);
  }
  if (!data.contacts.length) peers.append(el("small","尚未绑定 QQ 会话"));
  $("#qqAccount").replaceChildren(el("p","主号电脑权限 · "+({"workspace-write":"工作区读写","read-only":"只读",disabled:"关闭"}[data.mode])),
    el("small","最近核对账号 · "+when(data.checked)),el("small","只显示近 30 天诊断，不含聊天正文。"));
}
async function refresh(full=false) {
  if (!sheet.open || document.hidden) return;
  clearTimeout(timer);
  snapshotRead?.abort();
  const request = snapshotRead = new AbortController();
  try {
    const data = await api(base,{signal:request.signal});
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
  } catch(e) { if (e.name !== "AbortError") $("#qqHealth").textContent = e.message; }
  finally { if (!request.signal.aborted && sheet.open && !document.hidden) timer=setTimeout(refresh,10000); }
}
function stop() {
  clearTimeout(timer);
  snapshotRead?.abort();
  activeRead?.abort();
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
const space = $("#qqSpace");
let spaceRead;
function clearSpace() {
  spaceRead?.abort();
  space?.replaceChildren();
}
function spacePager(parent, label, url, render) {
  const buttonMore = button(label, () => load(offset));
  const status = el("small");
  status.role = "status";
  let offset = 0;
  parent.append(status,buttonMore);
  const {signal} = spaceRead;
  async function load(pos) {
    if (buttonMore.disabled || signal.aborted) return;
    buttonMore.disabled = true;
    status.textContent = "正在读取…";
    try {
      const data = await api(url+pos,{signal,cache:"no-store"});
      if (signal.aborted) return;
      const page = render(data,pos);
      status.before(...page);
      offset = data.next;
      buttonMore.hidden = offset == null || !page.length;
      buttonMore.textContent = label;
      status.textContent = page.length ? "" : pos ? "没有更多内容" : "暂无内容";
    } catch(e) {
      if (!signal.aborted) {
        status.textContent = e.message;
        buttonMore.textContent = "重试";
      }
    } finally { buttonMore.disabled = false; }
  }
  load(0);
}
function showSpace() {
  clearSpace();
  spaceRead = new AbortController();
  const seen = new Set();
  spacePager(space,"更早的说说",base+"/space?pos=",(data,pos)=>{
    const page = [];
    if (!pos) {
      const profile = el("header",null,"qqCard");
      profile.append(el("strong",data.name || "小号空间"),el("p",data.description || "还没有空间说明"));
      space.prepend(profile);
    }
    for (const post of data.items) {
      if (seen.has(post.key)) continue;
      seen.add(post.key);
      const card = el("article",null,"qqCard");
      const body = el("p",post.content || (post.images ? "图片说说" : "无文字内容"));
      const detail = el("details");
      detail.append(el("summary","详情与评论 · "+post.comments));
      detail.ontoggle = () => {
        if (!detail.open) return;
        detail.ontoggle = null;
        const url = base+"/space/detail?post="+post.key+"&page="+pos+"&pos=";
        spacePager(detail,"更多评论",url,(result,start)=>{
          if (!start && result.content) body.textContent = result.content;
          return result.comments.map(c=>{
            const node = el("div");
            node.append(el("small",(c.name || "访客")+" · "+when(c.time)),el("p",c.content));
            for (const r of c.replies) node.append(el("blockquote",(r.name || "访客")+" · "+r.content));
            return node;
          });
        });
      };
      card.append(el("small",when(post.time)+(post.private?" · 私密":"")+
        (post.images?" · "+post.images+" 张图片":"")),body,detail);
      page.push(card);
    }
    return page;
  });
}
// An already-open PWA may still have the previous shell after a worker update.
const tabs = ["联系人","控制台","账号"];
if (space) {
  $("#qqSpaceRefresh").onclick=showSpace;
  tabs.push("空间");
}
const select = panel(sheet,tabs,name=>{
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
  stop();
  closeDirectory();
  clearSpace();
  memoryRead?.abort();
  history.replaceChildren();
  form.hidden = history.hidden = true;
});
document.addEventListener("visibilitychange",()=>document.hidden ? stop() : refresh());
export function openChannels() {
  select();
  sheet.showModal();
  feedback("");
  refresh(true);
}
