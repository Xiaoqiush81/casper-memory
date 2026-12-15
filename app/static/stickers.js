import { $, api } from "./ui.js";
import { el, button } from "./channel_ui.js";

export function stickerShelf(feedback) {
  const shelf=$("#qqStickers"), list=$("#qqFaceList"), next=$("#qqFaceMore");
  const path="/api/channels/qq/stickers";
  let items=[], offset=0;
  async function busy(node, run) {
    node.disabled=true;
    try { await run(); } catch(e) { feedback(e.message); }
    finally {node.disabled=false;}
  }
  function card(item) {
    const row=el("div",null,"qqCard"), img=el("img"), tag=el("input"), enabled=el("input");
    img.alt=item.label || "表情预览";
    img.width=img.height=88;
    api("/api/attachments/"+item.asset,{responseType:"blob"}).then(blob=>{
      if(!row.isConnected) return;
      const src=URL.createObjectURL(blob);
      img.onload=img.onerror=()=>URL.revokeObjectURL(src);
      img.src=src;
    }).catch(()=>{img.alt="表情暂时看不到";});
    tag.value=item.label;
    tag.maxLength=64;
    tag.placeholder="例如，猫猫探头，表示好奇";
    tag.setAttribute("aria-label","表情标签");
    const use=el("label");
    enabled.type="checkbox"; enabled.checked=!!item.enabled;
    use.append(enabled,item.native?"使用 QQ 收藏原表情":"使用这张图片");
    const actions=el("div",null,"qqActions");
    const url=path+"/"+item.id;
    actions.append(button("帮我认",e=>busy(e.currentTarget,async()=>{
      const old=tag.value;
      const data=await api(url+"/describe",{method:"POST"});
      if(tag.value===old) tag.value=data.label;
      feedback("已写好标签，满意再保存");
    })),button("保存",e=>busy(e.currentTarget,async()=>{
      await api(url,{method:"PUT",body:JSON.stringify({label:tag.value,enabled:enabled.checked})});
      feedback("已保存表情");
    })),button("移出",e=>busy(e.currentTarget,async()=>{
      await api(url,{method:"DELETE"});
      row.remove();
    })));
    row.append(img,use,tag,actions);
    return row;
  }
  function more() {
    list.append(...items.slice(offset,offset+6).map(card));
    offset+=6;
    next.hidden=offset>=items.length;
  }
  async function load(){
    items=await api(path);
    offset=0;
    list.replaceChildren();
    if(!items.length) list.append(el("small","这里还没有表情。"));
    more();
  }
  next.onclick=more;
  shelf.ontoggle=()=>{if(shelf.open) load().catch(e=>feedback(e.message));else list.replaceChildren();};
  $("#qqSyncFaces").onclick=e=>busy(e.currentTarget,async()=>{
    const r=await api(path+"/sync",{method:"POST"});
    feedback("同步 "+r.added+" 张"+(r.failed?"，未取到 "+r.failed+" 张":"")+(r.more?"，再点一次可以继续":""));
    await load();
  });
  const upload=$("#qqFaceFile");
  $("#qqAddFace").onclick=()=>upload.click();
  upload.onchange=()=>busy($("#qqAddFace"),async()=>{
    if(!upload.files.length) return;
    const body=new FormData();
    body.append("file",upload.files[0]);
    upload.value="";
    await api(path,{method:"POST",body});
    await load();
  });
}
