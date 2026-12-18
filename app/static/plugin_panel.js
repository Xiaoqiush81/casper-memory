import { panel } from "./panels.js?v=79";
import { $, api } from "./ui.js";

const plugins = {
  voice: ["语音转写与合成", "把录音交给 ElevenLabs 转写，或把回复文字交给所选服务商合成。模型直接听音频在模型档案设置。"],
  snow: ["Snow · QQ 扩展互动", "小号在线时可查私聊和群历史、转发、撤回、戳一戳、处理申请、改状态、管理表情、群成员、群名片和文件。独立授权，包含删除、移出群等操作。"],
  images: ["聊天画图", "在当前聊天生成新图。关闭后仍能使用单独授权的 QQ 头像功能。"],
  bots: ["跨平台转发", "向已绑定的 Telegram 或 Discord 主号转发消息和附件。"],
  account: ["QQ 基础互动", "按渠道设置发消息和附件、改资料、看群和操作空间。关闭不影响正常聊天和 Snow。"],
  space: ["聊天发说说", "需开启渠道的发说说权限。可发布说说、修改默认可见范围。查未登记的读者需开 QQ 基础互动和好友查询。自主发布另设。"],
  summary: ["动态上下文压缩", "按剩余空间提取早期原话、决定与待办，不额外调用模型。"],
  time: ["时间感知", "需要时补充当地时间和上次聊天的间隔。"],
  life: ["近期生活与约定", "参考近七天的安排和变动。有本地语义模型时，也会联想相关经历。关闭会暂停静默活动并解除小家主动问候。"],
};
const outcomes = {
  disabled: "未启用", empty: "未提供资料", no_budget: "预算不足",
  included: "已加入", error: "异常跳过",
};

export function pluginReport(stats) {
  return Object.entries(stats.plugins).map(([id, status]) => {
    const part = stats.parts?.find(item => item.plugin === id);
    const cost = part ? "（约 " + part.tokens + " Token）" : "";
    return (plugins[id]?.[0] || id) + " · " + (outcomes[status] || status) + cost;
  });
}

export function initPluginPanel(state) {
  const sheet = $("#pluginSheet");
  const selectPane = panel(sheet, ["插件与回复", "自主活动"]);
  $("#closePlugins").onclick = () => sheet.close();
  const options = $("#pluginOptions");
  const feedback = $("#pluginFeedback");
  const checkIn = $("#pluginCheckIn");

  const voice = $("#voiceForm");
  async function saveVoice(clear) {
    const fields = voice.elements;
    const body = Object.fromEntries(new FormData(voice));
    try {
      const result = await api("/api/plugins/voice/settings", {method:"PUT", body:JSON.stringify({...body, clear})});
      render(result, true);
      $("#voiceStatus").textContent = clear ? "已清除语音设置" : "已保存，下一条消息生效。";
    } catch (error) { $("#voiceStatus").textContent = error.message; }
    finally { fields.eleven.value = fields.mini.value = ""; }
  }
  voice.onsubmit = event => { event.preventDefault(); saveVoice(false); };
  $("#clearVoice").onclick = () => { if (confirm("清除本机语音密钥和音色设置？")) saveVoice(true); };
  sheet.addEventListener("close", () => { voice.reset(); $("#voiceStatus").textContent = ""; });
  const form = $("#activityForm");
  const fields = form.elements;
  const info = $("#activityFeedback");
  const stop = $("#stopActivity");

  const numbers = ["idle", "cooldown", "limit", "browse_interval", "browse_limit"];
  let savedRules;
  const clock = (rules, key) => [rules[key], rules[key + "_minute"] ?? 0]
    .map(n => String(n).padStart(2, "0")).join(":");

  function showHours() {
    const full = fields.all_day.checked;
    $("#activityWindow").hidden = full;
    fields.start.disabled = fields.end.disabled = full;
    const start = fields.start.value, end = fields.end.value;
    const same = !full && start && start === end;
    fields.end.setCustomValidity(same ? "全天开放请打开「全天候」，否则请选不同的时间。" : "");
    $("#activityHours").textContent = full ? "全天 24 小时都可以尝试，仍遵守暂停、间隔和次数上限。"
      : same ? fields.end.validationMessage
      : !start || !end ? "请选择开始和结束时间，例如 09:30 到 21:00。"
      : "按电脑时间，从 " + start + " 到 " + (end < start ? "次日 " : "") + end + "，到点停止。";
  }
  function syncBubbles() {
    const custom = fields.bubbles_mode.value === "custom";
    $("#customBubblesRow").hidden = !custom;
    fields.bubbles.disabled = !custom;
  }
  fields.bubbles_mode.onchange = syncBubbles;
  fields.all_day.onchange = fields.start.oninput = fields.end.oninput = showHours;
  form.addEventListener("invalid", event => {
    if (event.target.closest("[data-pane]")?.hidden) selectPane("自主活动");
  }, true);

  function render(data, fill = false) {
    if (fill && data.voice) {
      const f = voice.elements;
      for (const name of ["provider","voice_id","model"]) f[name].value = data.voice[name] || "";
      f.eleven.placeholder = data.voice.listen ? "已保存" : "转写或朗读时填写";
      f.mini.placeholder = data.voice.has_mini ? "已保存" : "选择 MiniMax 时填写";
    }
    const life = data.plugins.find(item => item.id === "life");
    const target = data.check_in_chat;
    const { rules, status, attempts, sent, zone, usage = [] } = data.activity;
    $("#activityUsage").replaceChildren(...usage.map(row => {
      const line = document.createElement("p");
      const ratio = row.input_tokens ? Math.round(100 * row.cached_tokens / row.input_tokens) + "%" : "暂无数据";
      line.textContent = row.kind + " · " + (row.model || row.provider) + " · " + row.calls + " 次 · 输入 "
        + row.input_tokens.toLocaleString() + " · 缓存 " + row.cached_tokens.toLocaleString() + "（" + ratio
        + "） · 输出 " + row.output_tokens.toLocaleString();
      return line;
    }));
    if (!usage.length) $("#activityUsage").textContent = "今天还没有调用记录";
    checkIn.textContent = !life?.enabled ? "先在「插件与回复」启用近期生活与约定"
      : !target ? "到目标对话的「对话选项」开启「在这里主动问候」"
      : (target === state.currentId ? "本对话" : "其他对话") + " · " + status;
    const browsing = !rules.browse ? "已关闭" : !life?.enabled ? "请先启用「近期生活与约定」"
      : data.activity.browse_status || "等待新消息或下次检查";
    $("#browseStats").textContent = "今天看群 " + data.activity.browsed + " 次 · " + browsing;
    $("#activityStats").textContent = "今天尝试 " + attempts + " 次，已发送 " + sent + " 次 · "
      + (rules.limit === 0 ? "每日不限次" : "今天还可尝试 " + Math.max(0, rules.limit - attempts) + " 次")
      + " · 电脑 " + zone;
    stop.hidden = !target;
    if (fill) {
      savedRules = rules;
      const b = Number(data.bubbles ?? 1);
      fields.bubbles_mode.value = b === 0 || b === 1 ? String(b) : "custom";
      fields.bubbles.value = b >= 2 ? b : 6;
      syncBubbles();
      fields.all_day.checked = rules.all_day;
      fields.start.value = clock(rules, "start");
      fields.end.value = clock(rules, "end");
      showHours();
      fields.browse.checked = rules.browse;
      for (const name of ["mode", ...numbers]) fields[name].value = rules[name];
      fields.wait_reply.checked = rules.wait_reply;
      const date = new Date(rules.paused_until * 1000);
      fields.paused_until.value = rules.paused_until > Date.now() / 1000
        ? new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16) : "";
      form.hidden = false;
    }
    const entries = data.tools || [];
    const heading = (text, items) => {
      const title = document.createElement("strong");
      title.textContent = text + " · 已开 " + items.filter(item => item.enabled).length + " / " + items.length;
      return title;
    };
    const rows = [...entries, ...data.plugins].map(({ id, enabled, available }, index) => {
      const label = document.createElement("label");
      const copy = document.createElement("span");
      const title = document.createElement("strong");
      const hint = document.createElement("small");
      const input = document.createElement("input");
      const [name, description] = plugins[id] || [id, ""];
      title.textContent = name;
      hint.textContent = available ? description : "本机配置已停用";
      if (id === "voice" && available) {
        const status = data.voice || {};
        hint.textContent += " 转写" + (status.listen ? "已配置" : "未配置") +
          " · 合成" + (status.speak ? "已配置 " + status.provider : "未配置") + "。在下方「语音消息」设置。";
      }
      input.type = "checkbox";
      input.setAttribute("aria-label", name);
      input.checked = enabled;
      input.disabled = !available;
      input.onchange = async () => {
        if (id === "life" && !input.checked && target &&
            !confirm("关闭后会暂停静默活动并解除主动问候，重新启用时需单独设置。确定关闭吗？")) {
          input.checked = enabled;
          return;
        }
        options.disabled = true;
        feedback.textContent = "正在保存…";
        try {
          const result = await api("/api/plugins/" + id, {
            method: "PUT", body: JSON.stringify({ enabled: input.checked }),
          });
          render(result);
          feedback.textContent = name + (input.checked ? "已开启" : "已关闭");
        } catch (error) {
          input.checked = enabled;
          feedback.textContent = error.message;
        } finally {
          options.disabled = false;
          if (sheet.open) options.querySelectorAll("input")[index]?.focus({ preventScroll: true });
        }
      };
      copy.append(title, hint);
      label.append(copy, input);
      return label;
    });
    const context = rows.splice(entries.length);
    options.replaceChildren(heading("聊天工具", entries), ...rows, heading("上下文插件", data.plugins), ...context);
  }

  form.onsubmit = async event => {
    event.preventDefault();
    const activity = { mode: fields.mode.value, wait_reply: fields.wait_reply.checked,
      paused_until: fields.paused_until.value ? new Date(fields.paused_until.value).getTime() / 1000 : 0 };
    activity.all_day = fields.all_day.checked;
    for (const name of ["start", "end"]) {
      const time = activity.all_day ? clock(savedRules, name) : fields[name].value;
      [activity[name], activity[name + "_minute"]] = time.split(":").map(Number);
    }
    activity.browse = fields.browse.checked;
    for (const name of numbers) activity[name] = fields[name].valueAsNumber;
    const submit = form.querySelector("[type=submit]");
    submit.disabled = true;
    info.textContent = "正在保存…";
    try {
      const bubbleValue = fields.bubbles_mode.value === "custom"
        ? Math.max(2, Math.min(12, Number(fields.bubbles.value) || 6))
        : Number(fields.bubbles_mode.value);
      const result = await api("/api/plugins", { method: "PUT",
        body: JSON.stringify({ activity, bubbles: bubbleValue }) });
      savedRules = result.activity.rules;
      render(result);
      info.textContent = "已保存，下轮生效。";
    } catch (error) { info.textContent = error.message; }
    finally { submit.disabled = false; }
  };

  stop.onclick = async () => {
    stop.disabled = true;
    try {
      await api("/api/push/proactive", { method: "PUT", body: JSON.stringify({ chat: null }) });
      render(await api("/api/plugins"));
      info.textContent = "已关闭主动问候。";
    } catch (error) { info.textContent = error.message; }
    finally { stop.disabled = false; }
  };

  $("#openPlugins").onclick = async () => {
    selectPane();
    sheet.showModal();
    if (options.disabled) return;
    options.disabled = true;
    options.replaceChildren();
    form.hidden = true;
    info.textContent = "";
    feedback.textContent = "正在读取插件设置…";
    try {
      render(await api("/api/plugins"), true);
      feedback.textContent = "插件开关即时保存。回复与活动设置修改后请点保存。";
    } catch (error) { feedback.textContent = error.message; }
    finally { options.disabled = false; }
  };
}
