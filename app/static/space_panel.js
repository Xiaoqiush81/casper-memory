import { $, api } from "./ui.js";
import { el, button } from "./channel_ui.js";

const base = "/api/channels/qq";
const when = ts => ts ? new Date(ts*1000).toLocaleString() : "暂无";
const who = $("#qqSpaceWho"), draft = $("#qqSpaceDraft"), result = $("#qqSpaceResult");
let editingRevision;

export function updateSpace(contacts) {
  if (!who) return;
  const options = [new Option("小号空间","0")];
  for (const c of contacts) {
    const access = c.options.space;
    if (c.scene!=="friend" || !["read","interact"].includes(access)) continue;
    const option=new Option(c.alias+" · "+c.suffix,c.id);
    option.dataset.access=access;
    options.push(option);
  }
  const key=o=>[o.value,o.text,o.dataset.access];
  if (JSON.stringify([...who.options].map(key))===JSON.stringify(options.map(key))) return;
  const previous=who.value;
  who.replaceChildren(...options);
  who.value=options.some(o=>o.value===previous)?previous:"0";
  who.dispatchEvent(new Event("change"));
}
who?.addEventListener("change",()=>{
  if (!who.closest("section").hidden && who.closest("dialog").open) showSpace();
});

const labels={like:"点赞",unlike:"取消点赞",comment:"发表评论",publish:"发布给小猪"};
async function send(control, path, body, preview) {
  if (control.disabled || !confirm(preview)) return false;
  control.disabled=true;
  result.textContent="提交中，请勿重复操作…";
  try {
    const data=await api(base+"/space/"+path,{method:"POST",body});
    result.textContent=({accepted:"协议已接收，请在 QQ 核对结果",
      unknown:"结果未知，请先在 QQ 核对。小家不会自动重发。 "})[data.state];
    return data.state!=="unknown";
  } catch(e) {
    result.textContent=e.status ? e.message : "连接中断，请先在 QQ 核对结果";
    if (e.status && e.status<500) control.disabled=false;
    return false;
  } finally {
    result.scrollIntoView({block:"nearest"});
  }
}
function interact(control, data, target) {
  return send(control,"interact",JSON.stringify({...data,request_id:crypto.randomUUID()}),
    "使用已绑定小号"+labels[data.action]+"？互动可能对其他人可见。\n"+target+
    (data.content?"\n\n"+data.content:""));
}
function commentForm(parent,ref,label) {
  const prior=parent.querySelector(":scope > .spaceComment");
  if (prior) return prior.remove();
  const box=el("div",null,"spaceComment"), input=el("textarea");
  input.maxLength=1000;
  input.placeholder=ref.reply?"回复这条评论":"写下评论";
  box.append(input,button("预览并确认",async e=>{
    const content=input.value.trim();
    if (!content) return input.focus();
    input.disabled=true;
    if (await interact(e.currentTarget,{...ref,action:"comment",content},label)) box.remove();
    else input.disabled=false;
  }));
  parent.append(box);
  input.focus();
}
if (draft) {
  const file=draft.querySelector("input"), image=draft.querySelector("img");
  const text=draft.querySelector("textarea"), publish=draft.querySelector("button");
  file.onchange=()=>{
    if (image.src) URL.revokeObjectURL(image.src);
    image.hidden=true;
    const caption = file.parentElement.querySelector("small");
    caption.textContent = "可选 · 最多 5 MB";
    if (!file.files.length) return;
    if (file.files[0].size>5*1024*1024) {
      file.value="";
      result.textContent="图片不能超过 5 MB";
      return;
    }
    caption.textContent = file.files[0].name;
    image.src=URL.createObjectURL(file.files[0]);
    image.hidden=false;
  };
  publish.onclick=async()=>{
    const content=text.value.trim();
    if (!content) return text.focus();
    const body=new FormData();
    body.set("request_id",crypto.randomUUID());
    body.set("content",content);
    body.set("audience","owner");
    if(file.files.length) body.set("image",file.files[0]);
    text.disabled=file.disabled=true;
    if(await send(publish,"publish",body,"发布到小号空间，只给小猪主号看？"+
        (file.files.length?"包含预览图 1 张。":"")+"\n\n"+content)){
      if (editingRevision) {
        const revision=editingRevision;
        editingRevision=null;
        try {
          await api(base+"/space/proposal/"+revision,{method:"DELETE"});
          if (proposal.dataset.revision===revision) proposal.hidden=true;
        } catch {
          result.textContent+=" 草稿状态已变化，请刷新核对。";
        }
      }
      text.value=file.value="";
      file.onchange();
      draft.open=false;
      publish.disabled=false;
    } else if (publish.disabled) {
      publish.textContent="结果待核对，请先查看 QQ";
      text.oninput=()=>{publish.disabled=false;publish.textContent="预览并确认";text.oninput=null;};
    }
    text.disabled=file.disabled=false;
  };
}
const proposal=$("#qqProposal");
async function reviewDraft(signal) {
  if(!proposal) return;
  try {
    const data=await api(base+"/space/proposal",{signal,cache:"no-store"});
    if (!data || signal.aborted) return;
    proposal.dataset.revision=data.revision;
    const edit=()=>{
      const input=draft.querySelector("textarea");
      if(input.disabled || (input.value.trim() && !confirm("替换当前编辑的文字？"))) return;
      input.value=data.body;
      editingRevision=data.revision;
      input.dispatchEvent(new Event("input"));
      draft.open=true;
      input.focus();
    };
    const remove=async()=>{
      if(!confirm("丢弃这条待审核草稿？")) return;
      try{
        await api(base+"/space/proposal/"+data.revision,{method:"DELETE"});
        if (editingRevision===data.revision) editingRevision=null;
        proposal.hidden=true;
        proposal.replaceChildren();
      }catch(e){result.textContent=e.message;}
    };
    proposal.replaceChildren(el("strong","Casper 留下的草稿"),el("small",when(data.created)+" · 尚未发布"),
      el("p",data.body),button("编辑草稿",edit),button("丢弃",remove));
    proposal.hidden=false;
  }catch(e){if(!signal.aborted) result.textContent=e.message;}
}
const space = $("#qqSpace");
let spaceRead;
export function clearSpace() {
  spaceRead?.abort();
  space?.replaceChildren();
  if (proposal) {proposal.hidden=true;proposal.replaceChildren();}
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
export function showSpace() {
  const sid = Number(who?.value || 0);
  if (draft) draft.hidden = !!sid;
  const label = who?.selectedOptions[0]?.textContent || "小号空间";
  const canWrite = !!who && (!sid || who.selectedOptions[0]?.dataset.access==="interact");
  clearSpace();
  spaceRead = new AbortController();
  if(!sid) reviewDraft(spaceRead.signal);
  const seen = new Set();
  spacePager(space,"更早的说说",base+"/space?sid="+sid+"&pos=",(data,pos)=>{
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
        const url = base+"/space/detail?sid="+sid+"&post="+post.key+"&page="+pos+"&pos=";
        spacePager(detail,"更多评论",url,(result,start)=>{
          if (!start && result.content) body.textContent = result.content;
          return result.comments.map(c=>{
            const node = el("div");
            node.append(el("small",(c.name || "访客")+" · "+when(c.time)),el("p",c.content));
            for (const r of c.replies) node.append(el("blockquote",(r.name || "访客")+" · "+r.content));
            if(canWrite && c.key) node.append(button("回复评论",()=>commentForm(node,
              {sid,page:pos,post:post.key,reply:c.key,offset:start}, label+" · 回复 "+c.name+"「"+c.content.slice(0,60)+"」")));
            return node;
          });
        });
      };
      card.append(el("small",when(post.time)+(post.private?" · 私密":"")+
        (post.images?" · "+post.images+" 张图片":"")),body,detail);
      if (canWrite) {
        const ref={sid,page:pos,post:post.key};
        const subject=label+" · "+when(post.time)+"\n"+post.content.slice(0,120);
        const actions=el("div",null,"qqActions");
        const likes=el("details");
        likes.append(el("summary","点赞或取消"),...["like","unlike"].map((action,i)=>
          button(i?"取消点赞":"点赞",e=>interact(e.currentTarget,{...ref,action},subject))));
        actions.append(likes,button("写评论",()=>commentForm(card,ref,subject)));
        card.append(actions);
      }
      page.push(card);
    }
    return page;
  });
}
