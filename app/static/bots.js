import { api, button, el } from "./ui.js";

const base="/api/channels/bots";
const states={queued:"排队中",running:"正在处理",sending:"发送中",sent:"已发送",failed:"处理失败",unknown:"结果待核对",skipped:"未执行",cancelled:"已取消等待",expired:"消息已过期或权限有变化"};
function input(form,title,type,value){
  const label=el("label",title), node=el("input");
  node.type=type;
  if(type==="checkbox")node.checked=value;
  else {node.value=value;node.required=true;}
  label.append(node);
  form.append(label);
  return node;
}

function group(card,item,save,limit){
  const box=el("details",null,"qqCard");
  box.append(el("summary",item.alias?item.alias+(item.enabled?" · 已开启":" · 已暂停"):"添加群聊"));
  const form=el("form",null,"botForm");
  const peer=input(form,"群或频道 ID","text",item.peer||"");
  peer.readOnly=!!item.peer;
  const alias=input(form,"备注","text",item.alias||"");
  alias.maxLength=40;
  const days=input(form,"记住最近几天","number",item.days??30);
  Object.assign(days,{min:1,max:365});
  const daily=input(form,"每天最多回应几次","number",item.daily??30);
  Object.assign(daily,{min:0,max:500});
  const media=input(form,"允许看群里的图片和转写语音","checkbox",!!item.media);
  const files=input(form,"允许读群里的文本附件","checkbox",!!item.files);
  const enabled=input(form,"允许回应群内的 @","checkbox",!!item.enabled);
  const submit=el("button","保存群聊","ghost");
  form.append(el("small","填 0 不限次数。只处理点名机器人的消息。每次最多 "+limit+" 个附件，文本每份读前 3000 字。不用主号记忆，不能委派电脑任务。"),submit);
  form.onsubmit=e=>{
    e.preventDefault();
    save("/group",{peer:peer.value.trim(),alias:alias.value.trim(),days:+days.value,daily:+daily.value,enabled:enabled.checked,media:media.checked,files:files.checked},submit);
  };
  if(item.id){
    const remove=button("删除群聊登记",()=>{
      if(confirm("删除「"+item.alias+"」的登记和本地聊天记忆？机器人不会退群。"))
        save("/group/"+item.id,null,remove,"DELETE");
    });
    form.append(remove);
  }
  box.append(form);
  card.append(box);
}

function render(bot,host){
  const tg=bot.kind==="telegram", name=bot.capabilities.name;
  const card=el("article",null,"qqCard"),note=el("small");
  note.setAttribute("role","status");
  const p=bot.preferences;
  const url=base+"/"+bot.kind;
  const save=async (path,data,node,method=data?"PUT":"POST")=>{
    node.disabled=true;
    try{
      await api(url+path,{method,body:data?JSON.stringify(data):undefined});
      await showBots(host,method==="DELETE"?"已删除群聊登记":"已保存");
    }catch(e){note.textContent=e.message;node.disabled=false;}
  };
  card.append(el("strong",name+" · "+(!p.enabled?"已暂停":bot.online?"在线":"正在重连")),
    el("small",(bot.name?"@"+bot.name+" · ":"")+(bot.bound?"主号尾号 "+bot.bound:"还没绑定主号")),note);
  if(!bot.bound && bot.online){
    const result=el("div",null,"botForm");
    const make=button("获取一次性口令",async()=>{
      make.disabled=true;
      try {
        const {code}=await api(url+"/code",{method:"POST"});
        const field=input(result,"口令","text",code);
        field.readOnly=true;
        result.append(button("复制口令",async()=>{
          try{await navigator.clipboard.writeText(code);note.textContent="已复制";}
          catch{field.select();note.textContent="请长按复制。";}
        }),el("small","十分钟内把整行私发给机器人，收到确认后点刷新。不要发到群里。"));
        const link=el("a","打开 "+name);
        link.href=tg?"https://t.me/"+encodeURIComponent(bot.name):"https://discord.com/users/"+bot.id;
        link.target="_blank";link.rel="noopener noreferrer";
        result.append(link);
      }catch(e){note.textContent=e.message;make.disabled=false;}
    });
    card.append(make,result);
  }
  const form=el("form",null,"botForm");
  const enabled=input(form,"保持连接","checkbox",p.enabled);
  const data={...p};
  const switches={};
  let worker;
  const directories=[];
  const hours={};
  if(bot.bound){
    switches.media=input(form,"允许收发图片、语音和文件","checkbox",p.media);
    switches.actions=input(form,"允许使用聊天工具和接收跨平台转发","checkbox",p.actions);
    switches.progress=input(form,"派发电脑任务时报告进度","checkbox",p.progress);
    const panel=el("details",null,"qqCard"), times=el("div",null,"botForm"), timeBody=el("div",null,"botForm");
    panel.append(el("summary","自主活动（主动找我聊天）· "+(p.proactive?"已开启":"已关闭")),times);
    form.append(panel);
    switches.proactive=input(times,"开启主动找我聊天","checkbox",p.proactive);
    switches.wait_reply=input(timeBody,"等我回复后再发下一条","checkbox",p.wait_reply);
    for(const [key,title,min,max] of [["idle","空闲多久后联系（分钟）",15,1440],["daily","每天最多几次",1,30],["start","几点开始",0,23],["end","几点结束",0,24]]){
      hours[key]=input(timeBody,title,"number",p[key]);
      Object.assign(hours[key],{min,max});
    }
    timeBody.append(el("small","按电脑时间，每 15 分钟检查一次。0 到 24 为全天，22 到 8 为跨夜。"),
      button("设为全天（0 点到 24 点）",()=>{hours.start.value=0;hours.end.value=24;}));
    const syncProactive=()=>{ timeBody.hidden=!switches.proactive.checked; };
    switches.proactive.addEventListener("change",syncProactive);
    syncProactive();
    times.append(timeBody);
    const label=el("label","电脑委派权限");
    worker=el("select");
    for(const [value,text] of [["disabled","关闭"],["read-only","只读"],["workspace-write","可修改工作区"]]){
      worker.add(new Option(text,value,false,value===p.worker));
    }
    label.append(worker);
    form.append(label,el("small","用 /委派 开头可让它干活，发 /任务 查进度。开启「可修改工作区」后也能用你的 GitHub 账号操作仓库。"));
  }
  if(worker && bot.directories?.length){
    const extra=el("details",null,"qqCard"), list=el("div",null,"botForm");
    extra.append(el("summary","主号可额外写入的目录"),list);
    list.append(el("small","只对本平台主号的 /委派 生效。勾选盘符将允许写入整盘，好友和群聊不继承。改为只读或关闭并保存会清除选择。"));
    for(const path of bot.directories){
      directories.push([path,input(list,path,"checkbox",p.write_dirs?.includes(path))]);
    }
    const sync=()=>{extra.hidden=worker.value!=="workspace-write";};
    worker.addEventListener("change",sync);
    sync();
    form.append(extra);
  }
  const submit=el("button","保存 "+name+" 设置","ghost");
  form.onsubmit=e=>{
    e.preventDefault();
    for(const [k,v] of Object.entries(switches))data[k]=v.checked;
    for(const [k,v] of Object.entries(hours))data[k]=+v.value;
    if(worker)data.worker=worker.value;
    data.write_dirs=data.worker==="workspace-write"?directories.filter(([,box])=>box.checked).map(([path])=>path):[];
    data.enabled=enabled.checked;
    save("",data,submit);
  };
  form.append(submit);
  card.append(form);
  if(bot.bound){
    card.append(el("small",tg?"添加群后，用 /ask@机器人用户名 加空格提问。群 ID 以负号开头。":"填写服务器里的文字频道 ID，在消息开头 @ 机器人提问。"));
    if(bot.ownerLatest && bot.latest?.audience !== "owner"){
      card.append(el("small","主号上次投递 · "+states[bot.ownerLatest]));
    }
    for(const item of [...bot.groups,{}])group(card,item,save,bot.capabilities.max_files);
    const unlink=button("解除绑定",()=>{
      if(confirm("解除主号绑定并暂停这个平台的好友和群聊？已有记录保留。"))save("/unlink",null,unlink);
    });
    card.append(unlink);
  }
  if(bot.latest){
    const {state,elapsed,tokens,cached,first_ack,queued_ms}=bot.latest;
    const audience = {owner:"主号私聊",friend:"好友私聊",group:"群聊"}[bot.latest.audience];
    card.append(el("small","最近一次 · "+(audience ? audience+" · " : "")+states[state]+(elapsed!=null?" · "+(elapsed/1000).toFixed(1)+" 秒":"")+
      (queued_ms!=null?" · 排队 "+(queued_ms/1000).toFixed(1)+" 秒":"")+
      (first_ack!=null?" · 首次送达 "+(first_ack/1000).toFixed(1)+" 秒":"")+
      (bot.latest.files?" · 附件已确认 "+bot.latest.files_confirmed+"/"+bot.latest.files+" 份":"")+
      (tokens?" · 输入 "+tokens+" · 缓存命中 "+Math.round(100*cached/tokens)+"%":"")));
  }
  host.append(card);
}

export async function showBots(host,message=""){
  const status=el("small","正在读取机器人状态…");
  host.replaceChildren(status);
  try{
    const bots=await api(base,{cache:"no-store"});
    if(status.parentNode!==host)return;
    status.textContent=bots.length?(message||"已配置的机器人，好友请在「联系人」页签添加。"):"还没有配置 Telegram / Discord 机器人。";
    for(const bot of bots)render(bot,host);
  }catch(e){status.textContent=e.message;}
}
