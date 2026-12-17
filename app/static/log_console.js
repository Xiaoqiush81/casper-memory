import { $, api } from "./ui.js";
import { el, button } from "./channel_ui.js?v=140";

const filters = $("#qqFilters"), list = $("#qqEvents"), follow = $("#logFollow");
const base = "/api/channels/qq";
const labels = Object.fromEntries(Array.from(filters.elements.state.options, o => [o.value,o.text]));
const sources = Object.fromEntries(Array.from(filters.elements.source.options, o => [o.value,o.text]));
const actions = {
  send_qzone_msg:"发说说", comment_qzone:"评论", like_qzone:"点赞", unlike_qzone:"取消赞",
  delete_qzone_msg:"删除说说", set_qzone_msg_right:"修改可见范围", comment_qzone_public_feed:"评论推荐内容",
  reply_qzone_public_feed:"回复评论", forward_qzone_public_feed:"转发",
  set_qzone_public_like:"调整点赞", set_qzone_public_follow:"调整关注", set_qzone_public_upvote:"调整推荐"
};
const feedback = text => { $("#qqFeedback").textContent = text; };
const seconds = ms => ms == null ? "未测" : (ms / 1000).toFixed(2) + " 秒";
const when = ts => new Date(ts * 1000).toLocaleString("zh-CN", {month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hour12:false});
async function copy(text) {
  if (!text) return feedback("还没有可复制的日志");
  try { await navigator.clipboard.writeText(text); feedback("已复制"); }
  catch { feedback("请长按日志文字复制"); }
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
  const box = el("article");
  const details = el("details");
  const status = labels[row.state] || row.state;
  const duration = row.elapsed ?? row.ms?.sent ?? row.ms?.error;
  const calls = row.calls || [];
  const inputs = calls.reduce((sum,c) => sum + (c.input_tokens || 0),0);
  const cached = calls.reduce((sum,c) => sum + (c.cached_input_tokens || 0),0);
  const hit = inputs && calls.every(c => c.cached_input_tokens != null) ? "缓存 " + Math.round(100*cached/inputs) + "%" : "";
  const heading = [when(row.arrived), sources[row.source], row.alias, status].filter(Boolean).join("  ");
  const posts = row.posts || [];
  const note = [row.verb || actions[row.action] || row.model || row.action, hit,
    duration != null && seconds(duration), row.count != null && row.count + " 条", posts.length === 1 && posts[0].author,
    row.autonomous && row.alias !== "自主活动" && "自主活动",
    row.error && !["skipped","draft"].includes(row.state) && row.error].filter(Boolean).join("  ");
  const lines = [row.parts != null && "已确认 " + row.parts + " 段", ...timings(row.ms)];
  if (row.recipient) lines.push([row.recipient, row.message_id && "消息编号 " + row.message_id,
    row.verified ? "已核对收件人和网址，未核实已读" : "未核实已读"].filter(Boolean).join(" · "));
  if (row.state === "empty") lines.push("QQ 没返回可读记录。");
  if (row.alias === "空间活动" && row.state === "skipped") lines.push("这次没有发说说或互动。");
  if (row.state === "unchanged") lines.push("和上次相同，本次未调用模型。");
  if (row.action === "群历史" || row.action === "实时群消息") {
    if (row.state === "skipped") lines.push("已浏览，没选出话题。");
    if (row.state === "ready") lines.push("选出了一个话题，未在群里发言。");
  }
  for (const call of row.calls || []) {
    const {input_tokens:i, cached_input_tokens:c, output_tokens:o} = call;
    lines.push((call.kind === "worker" ? "派工" : "模型") + " · 输入 " + (i ?? "—") +
      " · 输出 " + (o ?? "—") + (i!=null && c!=null?" · 未缓存 "+Math.max(0,i-c):"") + " · 缓存 " + (i && c != null ? Math.round(100*c/i)+"%" : "未测"));
  }
  if (row.files) lines.push("附件已确认 " + row.files_confirmed + "/" + row.files + " 份");
  if (row.file_acks?.length) lines.push("附件消息编号 " + row.file_acks.join("、"));
  if (row.estimated) lines.push("上下文约 " + row.estimated + " 个 token");
  if (row.omitted!=null) lines.push("本轮略过 "+row.omitted+" 条"+(row.excerpt?"，另有 1 条保留首尾":""));
  const used = Object.entries(row.plugins || {}).filter(([,v])=>v==="included")
    .map(([k])=>({summary:"摘要",time:"时间",life:"生活"}[k] || k));
  if (used.length) lines.push("参考了 " + used.join("、"));
  const summary = el("summary", heading);
  if (note) summary.append(el("span","\n"+note));
  box.dataset.state = row.state;
  details.append(summary,el("pre",lines.filter(Boolean).join("\n")));
  for (const post of posts) {
    const item = el("div",null,"postSource");
    item.append(el("strong",[post.author || "空间动态", post.time && when(post.time),
      post.images && post.images + " 张图"].filter(Boolean).join(" · ")), el("div",post.title));
    if (/^https:\/\/user\.qzone\.qq\.com\/\d+\/mood\/[a-f0-9]{24}$/i.test(post.url)) {
      const link = el("a","打开原帖 ↗");
      link.href=post.url;
      link.target="_blank";
      link.rel="noopener noreferrer";
      item.append(link,button("复制链接",()=>copy(post.url)));
    }
    details.append(item);
  }
  details.append(button("复制这条",()=>copy(logText(box))));
  const check = el("input");
  check.type = "checkbox";
  check.setAttribute("aria-label","选择 " + heading);
  check.onchange = () => {
    pause();
    const n = list.querySelectorAll("input:checked").length;
    $("#qqCopy").textContent = n ? "复制选中 (" + n + ")" : "复制日志";
  };
  summary.onclick = pause;
  box.append(check,details);
  return box;
}

function logText(row) {
  const parts = [...row.querySelectorAll("summary,pre,.postSource strong,.postSource div,.postSource a")];
  return parts.map(n=>n.href || n.textContent).filter(Boolean).join("\n");
}

let jobsRead;
async function jobs(){
  const host=$("#qqJobs");
  if (!visible() || !host) return;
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

let page, activeRead, timer, paused=false, lastPage;
function multiSelect(on) {
  list.classList.toggle("selecting",on);
  $("#logSelect").setAttribute("aria-pressed",String(on));
  $("#logSelect").textContent=on ? "完成" : "多选";
  if (!on) {
    for (const check of list.querySelectorAll("input:checked")) check.checked=false;
    $("#qqCopy").textContent="复制日志";
  }
}
$("#logSelect").onclick=()=>{
  pause();
  multiSelect(!list.classList.contains("selecting"));
};
function pause() {
  paused=true;
  clearTimeout(timer);
  activeRead?.abort();
  follow.textContent = "跟随最新";
}
function visible() {
  return $("#channelSheet").open && !document.hidden && !$("#logPane").hidden;
}
function updated() {
  $("#logStatus").textContent = list.querySelectorAll("article").length + " 条 · " +
    new Date().toLocaleTimeString("zh-CN",{hour12:false}) + " 更新";
}
async function events(before="") {
  clearTimeout(timer);
  activeRead?.abort();
  const request = activeRead = new AbortController();
  const params = new URLSearchParams(new FormData(filters));
  params.set("before",before);
  if (!before && $("#openChannels").dataset.qq !== "false") jobs();
  try {
    const result = await api("/api/channels/logs?"+params,{signal:request.signal,cache:"no-store"});
    if (request.signal.aborted || !visible()) return;
    $("#logLinks").replaceChildren(...Object.entries(result.online).map(([kind,online]) =>
      el("span",sources[kind] + (online ? " 在线" : " 未连接"),online ? "online" : "")));
    const content = JSON.stringify(result.items);
    if (!before && lastPage === content) return updated();
    lastPage = before ? null : content;
    const rows = result.items.map(record);
    if (before) {
      list.append(...rows);
    } else {
      list.replaceChildren(...rows);
      $("#qqCopy").textContent = "复制日志";
      if (!rows.length) list.append(el("p","没有符合条件的记录"));
      list.scrollTop = 0;
    }
    page = result.next;
    $("#qqMore").hidden = !page;
    updated();
  } catch(e) {
    if (!request.signal.aborted) $("#logStatus").textContent = "更新失败，请刷新";
  } finally {
    if (!request.signal.aborted && visible() && !before) timer=setTimeout(()=>events(),6000);
  }
}

export function stopConsole() {
  clearTimeout(timer);
  jobsRead?.abort();
  activeRead?.abort();
}
export function startConsole(resume=false) {
  if (!visible() || (resume===true && paused)) return;
  paused=false;
  lastPage=null;
  multiSelect(false);
  follow.textContent = "暂停";
  const active = Array.from($("#logOptions").querySelectorAll("select"))
    .filter(s=>s.selectedIndex>0).length + Number(filters.elements.worker.checked);
  $("#logFilter").textContent=active ? "筛选 "+active : "筛选";
  feedback("");
  return events();
}
follow.onclick=()=>paused ? startConsole() : pause();
list.onscroll=()=>{
  if (!paused && list.scrollTop > 24) pause();
};
filters.onsubmit=e=>{e.preventDefault(); startConsole();};
filters.onchange=e=>{
  if (e.target.name==="q") return;
  const fields=filters.elements;
  if (e.target===fields.contact && fields.contact.value!=="0") fields.source.value="qq";
  if (e.target===fields.source && fields.source.value!=="qq") fields.contact.value="0";
  startConsole();
};
$("#clearLogs").onclick=()=>{
  filters.reset();
  startConsole();
};
filters.elements.q.oninput=pause;
$("#logRefresh").onclick=()=>startConsole();
$("#qqMore").onclick=()=>{pause();events(page);};
$("#qqCopy").onclick=()=>{
  const selected = list.querySelectorAll("input:checked");
  const rows = selected.length ? Array.from(selected,i=>i.closest("article")) : [...list.querySelectorAll("article")];
  copy(rows.map(logText).join("\n"));
};
$("#logFilter").onclick=async e=>{
  const opts=$("#logOptions");
  opts.hidden=!opts.hidden;
  e.currentTarget.setAttribute("aria-expanded",String(!opts.hidden));
  if(opts.hidden || $("#openChannels").dataset.qq==="false") return;
  try {
    const {contacts}=await api(base);
    if (!visible()) return;
    const select=filters.elements.contact, current=select.value;
    select.replaceChildren(new Option("全部联系人","0"),...contacts.map(c=>new Option("QQ · "+c.alias,c.id)));
    select.value=contacts.some(c=>String(c.id)===current) ? current : "0";
  } catch(e) { feedback(e.message); }
};
