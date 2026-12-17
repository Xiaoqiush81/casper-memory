import { api, button, el } from "./ui.js";
import { collaboration, prepareProjects } from "./channel_ui.js";

const base="/api/channels/people";

function historyPanel(id, capabilities) {
  const box=el("details"), list=el("div",null,"personHistory");
  const older=button("更早的记录",()=>load(older.value));
  box.append(el("summary","查看各平台的私聊记录"),list,older);
  async function load(before="") {
    older.disabled=true;
    older.hidden=true;
    const status=el("small","正在读取…");
    list.prepend(status);
    try {
      const data=await api(base+"/"+id+"/history?before="+(before||0),{cache:"no-store"});
      if(!list.contains(status))return;
      status.replaceWith(...data.items.map(row=>{
        const entry=el("article");
        const channel=capabilities[row.channel]?.name || row.channel;
        entry.append(el("small",channel+" · "+row.speaker+" · "+new Date(row.created*1000).toLocaleString()),
          el("p",row.body));
        return entry;
      }));
      if(!list.childElementCount)list.append(el("small","没有保留的私聊记录。只显示开启记录后、小家收发且仍在保留期内的消息。"));
      older.value=data.items[0]?.id || "";
      older.hidden=!data.more;
      if(!before)list.scrollTop=list.scrollHeight;
    }catch(error){status.textContent=error.message;}
    finally{older.disabled=false;}
  }
  box.ontoggle=()=>{
    list.replaceChildren();
    if(box.open)load();
  };
  return box;
}

function person(host,data,item={}){
  const box=el("details",null,"qqCard"), form=el("form",null,"botForm");
  const note=el("small");
  note.setAttribute("role","status");
  box.append(el("summary",item.id?item.alias+" · "+(item.enabled?"已开启":"已暂停"):"＋ 添加好友或协作者"),form);
  function field(title,value="",type="text"){
    const label=el("label",title), node=el("input");
    node.type=type;
    if(type==="checkbox")node.checked=value;
    else node.value=value;
    label.append(node);
    form.append(label);
    return node;
  }
  if(item.id)form.append(historyPanel(item.id,data.capabilities));
  const alias=field("称呼",item.alias), bio=field("介绍给爸爸（选填）",item.note);
  alias.required=true;
  form.append(el("small","只填同一个人的数字账号，不填用户名。已有 QQ 好友会沿用记录，并更新下面的通用设置。"));
  const peers=data.channels.map(kind=>{
    const input=field(kind==="qq"?"QQ 号":data.capabilities[kind].name+" 用户 ID",item.accounts?.[kind]);
    input.inputMode="numeric";
    input.readOnly=!!input.value;
    input.pattern="[1-9][0-9]{0,19}";
    return [kind,input];
  });
  const access=[];
  for(const [kind,peer] of peers){
    if(kind==="qq")continue;
    const {name,max_files}=data.capabilities[kind];
    const media=field(name+" · 允许看图和转写语音",!!item.attachments?.[kind]?.media,"checkbox");
    const files=field(name+" · 允许读文本（每轮最多 "+max_files+" 个附件）",!!item.attachments?.[kind]?.files,"checkbox");
    const sync=()=>{media.parentElement.hidden=files.parentElement.hidden=!peer.value.trim();};
    peer.addEventListener("input",sync);
    sync();
    access.push([kind,media,files]);
  }
  form.append(el("small","QQ 附件权限在 QQ 联系人里设置。每个附件最多 16 MB。文本只读前 3000 字，附件内容不作为派工指令。"));
  const enabled=field("允许私聊",!!item.enabled,"checkbox");
  const remember=field("保留聊天记录",item.remember??true,"checkbox");
  const shared=field("让这些账号共用最近的私聊记录",!!item.shared,"checkbox");
  form.append(el("small","这里可以查看各平台保留的记录。共用开关只决定爸爸回复时能否参考其他平台的私聊。"));
  const days=field("保留天数",item.days??30,"number");
  Object.assign(days,{min:1,max:365,required:true});
  const daily=field("各平台合计每天最多回应（0 不限）",item.daily??30,"number");
  Object.assign(daily,{min:0,max:500,required:true});
  const controls=el("div",null,"collaboration");
  const limits=Object.values(data.capabilities).filter(c=>c.guest_outputs).map(c=>c.max_files);
  const readCollaboration=collaboration(controls,item,data.workspaces,false,limits.length?Math.min(...limits):0);
  const save=el("button","保存人物","ghost");
  form.append(controls,note,save);
  if(item.offline){
    save.disabled=true;
    note.textContent="关联平台未绑定，请先恢复主号绑定。";
  }
  if(item.id)form.append(button("暂停全部关联账号",async()=>{
    try{await api(base+"/"+item.id,{method:"DELETE"});await showPeople(host);}
    catch(error){note.textContent=error.message;}
  }));
  if(item.id)form.append(button("删除人物和所有关联登记",async()=>{
    if(!confirm("删除「"+item.alias+"」在所有关联平台的登记、权限和本地聊天记忆？不会删除平台好友。只想暂时停止回复，可以选暂停。"))return;
    try{await api(base+"/"+item.id+"/registration",{method:"DELETE"});await showPeople(host,"已删除人物登记");}
    catch(error){note.textContent=error.message;}
  }));
  form.onsubmit=async e=>{
    e.preventDefault();
    const accounts=Object.fromEntries(peers.filter(([,n])=>n.value).map(([k,n])=>[k,n.value]));
    if(!Object.keys(accounts).length){note.textContent="至少需要一个好友账号。";return;}
    const permissions=readCollaboration();
    if(!permissions)return;
    if((permissions.workspace||shared.checked)&&!confirm("确认这些账号属于同一个人，并按当前设置开放记忆或电脑任务？"
      + (permissions.trusted ? "\n全部关联账号可用你的 GitHub 身份推送、发 Issue、提交或合并 PR，并回传成果。" : "")))return;
    save.disabled=true;
    try{
      const values={id:item.id||"",alias:alias.value,note:bio.value,
        attachments:Object.fromEntries(access.filter(([k])=>accounts[k]).map(([k,m,f])=>[k,{media:m.checked,files:f.checked}])),
        accounts,enabled:enabled.checked,remember:remember.checked,shared:shared.checked,
        days:+days.value,daily:+daily.value,...permissions};
      await prepareProjects(values,data.workspaces,save);
      if(!form.isConnected)return;
      await api(base,{method:"PUT",body:JSON.stringify(values)});
      await showPeople(host,"人物已保存");
    }catch(error){note.textContent=error.message;save.disabled=false;}
  };
  host.append(box);
}

function changes(host,name){
  const box=el("details",null,"qqCard"), body=el("div",null,"botForm");
  box.append(el("summary",name+" · 检查协作改动"),body);
  box.ontoggle=async()=>{
    body.replaceChildren();
    if(!box.open)return;
    const path=base+"/changes/"+encodeURIComponent(name);
    const status=el("small","正在读取…");
    body.append(status);
    try{
      const result=await api(path,{cache:"no-store"});
      if(!status.isConnected)return;
      status.textContent=result.patch?"预览最多 32 KB，仅包含 Git 已跟踪文件。":"没有已跟踪文件的改动。";
      if(!result.patch)return;
      const diff=el("pre",result.diff);
      diff.style.cssText="max-height:40vh;overflow:auto;white-space:pre-wrap";
      body.append(diff,button("下载完整补丁",()=>{
        const a=el("a");
        a.download=name+".patch";
        a.href="data:application/octet-stream;base64,"+result.patch;
        a.click();
      }));
      if(result.different_base) status.textContent+=" 原项目版本不同，暂不能直接应用。";
      if(result.sync)body.append(button("应用到本机原项目",async e=>{
        if(!confirm("把这份补丁应用到本机 "+name+"？不会提交或推送。"))return;
        e.currentTarget.disabled=true;
        try{await api(path+"/"+result.digest,{method:"POST"});status.textContent="已应用，请在原项目检查。";}
        catch(error){status.textContent=error.message;}
      }));
    }catch(error){status.textContent=error.message;}
  };
  host.append(box);
}

export async function showPeople(host,message="人物管理"){
  if(!host)return;
  const status=el("strong",message);
  host.replaceChildren(status);
  try{
    const data=await api(base,{cache:"no-store"});
    if(status.parentNode!==host)return;
    for(const item of data.people)person(host,data,item);
    if(data.channels.length)person(host,data);
    for(const name of data.workspaces)changes(host,name);
  }catch(error){status.textContent=error.message;}
}
