import { $, api } from "./ui.js";

const plugins = {
  summary: ["动态上下文压缩", "按剩余空间提取早期原话、决定与待办，不额外调用模型。"],
  time: ["时间感知", "需要时补充当地时间和上次聊天的间隔。"],
  life: ["近期生活与约定", "从可见对话里找出近期安排和变动。"],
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
  const options = $("#pluginOptions");
  const feedback = $("#pluginFeedback");
  const checkIn = $("#pluginCheckIn");

  const form = $("#activityForm");
  const fields = form.elements;
  const info = $("#activityFeedback");
  const stop = $("#stopActivity");

  function render(data, fill = false) {
    const life = data.plugins.find(item => item.id === "life");
    const target = data.check_in_chat;
    const { rules, status, attempts, sent, zone } = data.activity;
    const where = target ? (target === state.currentId ? "本对话" : "其他对话") : "在「对话选项」指定窗口后才会开启";
    checkIn.textContent = (life?.enabled ? where + " · " + status : "生活插件已关闭，活动暂停")
      + "。今日尝试 " + attempts + " 次，已发送 " + sent + " 次。主机时间 " + zone;
    stop.hidden = !target;
    if (fill) {
      fields.bubbles.value = data.bubbles;
      for (const name of ["mode", "start", "end", "idle", "cooldown", "limit"]) fields[name].value = rules[name];
      fields.wait_reply.checked = rules.wait_reply;
      const date = new Date(rules.paused_until * 1000);
      fields.paused_until.value = rules.paused_until > Date.now() / 1000
        ? new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16) : "";
      form.hidden = false;
    }
    options.replaceChildren(...data.plugins.map(({ id, enabled, available }, index) => {
      const label = document.createElement("label");
      const copy = document.createElement("span");
      const title = document.createElement("strong");
      const hint = document.createElement("small");
      const input = document.createElement("input");
      const [name, description] = plugins[id] || [id, ""];
      title.textContent = name;
      hint.textContent = available ? description : "本机配置已停用";
      input.type = "checkbox";
      input.setAttribute("aria-label", name);
      input.checked = enabled;
      input.disabled = !available;
      input.onchange = async () => {
        if (id === "life" && !input.checked && target &&
            !confirm("关闭后会同时解除主动问候，重新启用时需单独设置。确定关闭吗？")) {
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
    }));
  }

  form.onsubmit = async event => {
    event.preventDefault();
    const activity = { mode: fields.mode.value, wait_reply: fields.wait_reply.checked,
      paused_until: fields.paused_until.value ? new Date(fields.paused_until.value).getTime() / 1000 : 0 };
    for (const name of ["start", "end", "idle", "cooldown", "limit"]) activity[name] = fields[name].valueAsNumber;
    if (activity.start === activity.end) {
      info.textContent = "开始和结束时间不能相同。";
      return;
    }
    const submit = form.querySelector("[type=submit]");
    submit.disabled = true;
    info.textContent = "正在保存…";
    try {
      const result = await api("/api/plugins", { method: "PUT",
        body: JSON.stringify({ activity, bubbles: Number(fields.bubbles.value) }) });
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
    sheet.showModal();
    if (options.disabled) return;
    options.disabled = true;
    options.replaceChildren();
    form.hidden = true;
    info.textContent = "";
    feedback.textContent = "正在读取插件设置…";
    try {
      render(await api("/api/plugins"), true);
      feedback.textContent = "所有对话共用，下轮回复生效。关闭插件会保留原文。";
    } catch (error) { feedback.textContent = error.message; }
    finally { options.disabled = false; }
  };
}
