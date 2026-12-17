import { panel, loadSection } from "./panels.js?v=79";
import { enhanceChoices } from "./choices.js?v=77";
import { $, api, toast, button, el, effortNames, readCodexSettings } from "./ui.js";
import { initBilling } from "./billing.js?v=79";

const PRICE_FIELDS = ["#providerInputPrice", "#providerCachedPrice", "#providerOutputPrice"];

export function initProviderPanel({ elements, closeSidebar, refreshHealth }) {
  const visited = new Set();
  const selectPane = panel(elements.providerDialog, ["模型档案", "配置 API", "用量预算"], name => {
    if (visited.has(name)) return;
    visited.add(name);
    if (name === "模型档案") loadProviderProfiles();
    if (name === "用量预算") loadBilling();
  });

  let modelPrices;
  const loadBilling = initBilling(prices => {
    modelPrices = prices;
    applyKnownModelPrice();
  });

  function applyKnownModelPrice() {
    const official = /^https:\/\/api\.openai\.com(?:\/|$)/i.test($("#providerBaseInput").value.trim());
    const prices = official && $("#providerCurrency").value === "USD"
      ? modelPrices?.[$("#providerModelInput").value.trim()] : null;
    PRICE_FIELDS.forEach((selector, index) => {
      $(selector).placeholder = prices ? `参考估价 ${prices[index]} / 百万 tokens` : "未定价，请填写单价";
    });
  }

  function resetModelPrices() {
    PRICE_FIELDS.forEach((selector) => { $(selector).value = ""; });
    applyKnownModelPrice();
  }

  function setProviderModels(models, selected) {
    const select = $("#providerModelSelect");
    select.replaceChildren(...models.map(id => new Option(id, id)), new Option("手动填写模型 ID…", "__manual__"));
    select.value = models.includes(selected) ? selected : "__manual__";
    $("#providerModelInput").hidden = select.value !== "__manual__";
  }

  function syncProviderModel() {
    const input = $("#providerModelInput");
    const value = $("#providerModelSelect").value;
    input.hidden = value !== "__manual__";
    if (value !== "__manual__") input.value = value;
    else input.focus();
    resetModelPrices();
  }

  function syncAudio() {
    const field = $("#providerAudio");
    field.disabled = $("#providerType").value !== "openai-compatible";
    if (field.disabled) field.checked = false;
  }
  $("#providerType").addEventListener("change", syncAudio);
  function applyProviderPreset() {
    $("#providerAudio").checked = false;
    const preset = $("#providerPreset").value;
    const name = $("#providerProfileName");
    const type = $("#providerType");
    const model = $("#providerModelInput");
    const base = $("#providerBaseInput");
    const hint = $("#providerPresetHint");
    if (preset === "deepseek") {
      if (!name.value) name.value = "DeepSeek";
      type.value = "openai-compatible";
      if (!model.value) model.value = "deepseek-chat";
      base.value = "https://api.deepseek.com/v1";
      hint.textContent = "DeepSeek 使用 OpenAI-compatible Chat Completions。";
      $("#providerCurrency").value = "CNY";
    } else if (preset === "openai-credits") {
      if (!name.value) name.value = "OpenAI Pro credits";
      type.value = "openai-responses";
      model.value = "";
      base.value = "https://api.openai.com/v1";
      hint.textContent = "需先在 OpenAI API Platform 领取并绑定 Pro API credits；仍使用标准 API 地址和项目 API key。";
      $("#providerCurrency").value = "USD";
    } else if (preset === "openai") {
      if (!name.value) name.value = "OpenAI API";
      type.value = "openai-responses";
      model.value = "";
      base.value = "https://api.openai.com/v1";
      hint.textContent = "OpenAI 新项目默认使用 Responses API。";
    } else {
      type.value = "openai-compatible";
      base.value = "";
      hint.textContent = "自定义档案不会预填任何服务商地址。";
    }
    syncAudio();
    resetModelPrices();
  }

  function resetProviderForm() {
    $("#providerForm").reset();
    $("#providerProfileId").value = "";
    $("#providerPreset").value = "custom";
    $("#providerBaseInput").value = "";
    $("#providerKeyInput").required = true;
    $("#providerReasoningEffort").value = "";
    $("#providerCurrency").value = "USD";
    PRICE_FIELDS.forEach((id) => { $(id).value = ""; });
    setProviderModels([], "");
    $("#providerModelStatus").textContent = "填写 API 地址和密钥后自动获取模型；不支持列表接口时仍可手动输入。";
    applyProviderPreset();
  }

  async function refreshProviderModels({ silent = false } = {}) {
    const button = $("#refreshProviderModels");
    const status = $("#providerModelStatus");
    const profileId = $("#providerProfileId").value;
    const apiKey = $("#providerKeyInput").value;
    const apiBase = $("#providerBaseInput").value.trim();
    if (profileId && !apiKey && apiBase !== $("#providerBaseInput").dataset.savedBase) {
      status.textContent = "地址已修改，请填入对应密钥再拉取模型，避免显示原站点的模型。";
      return;
    }
    if (!profileId && (!apiKey || !apiBase)) {
      if (!silent) status.textContent = "请先填写 API 地址和 API Key。";
      return;
    }

    button.disabled = true;
    status.textContent = "正在获取可用模型……";
    try {
      const payload = profileId && !apiKey
        ? { profile_id: profileId }
        : { provider: $("#providerType").value, api_base: apiBase, api_key: apiKey };
      const result = await api("/api/provider-models", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setProviderModels(result.models, $("#providerModelInput").value);
      if (!$("#providerModelInput").value && result.models[0]) {
        $("#providerModelSelect").value = result.models[0];
        syncProviderModel();
      }
      status.textContent = `已获取 ${result.models.length} 个模型；点选择框即可挑选。`;
    } catch (error) {
      status.textContent = `自动获取失败：${error.message}；仍可手动输入模型 ID。`;
    } finally {
      button.disabled = false;
    }
  }

  function editProviderProfile(profile) {
    selectPane("配置 API");
    $("#providerProfileId").value = profile.id;
    $("#providerProfileName").value = profile.name;
    $("#providerPreset").value = "custom";
    $("#providerType").value = profile.provider;
    $("#providerModelInput").value = profile.model;
    setProviderModels([profile.model], profile.model);
    $("#providerBaseInput").value = profile.api_base;
    $("#providerBaseInput").dataset.savedBase = profile.api_base;
    $("#providerKeyInput").value = "";
    $("#providerKeyInput").required = false;
    $("#providerAudio").checked = Boolean(profile.native_audio);
    syncAudio();
    $("#providerReasoningEffort").value = profile.reasoning_effort || "";
    $("#providerCurrency").value = profile.currency || "USD";
    $("#providerInputPrice").value = profile.input_price ?? "";
    $("#providerCachedPrice").value = profile.cached_input_price ?? "";
    $("#providerOutputPrice").value = profile.output_price ?? "";
    $("#providerPresetHint").textContent = "正在编辑已保存档案；留空 API Key 会保留原密钥。";
    $("#providerProfileName").focus();
    refreshProviderModels({ silent: true });
  }

  async function testProviderConnection(path, button) {
    button.disabled = true;
    button.textContent = "正在测试";
    try {
      const result = await api(path, { method: "POST" });
      toast(`已接通 ${result.provider} · ${result.model}`);
      loadBilling().catch(error => toast(error.message));
    } catch (error) {
      toast(`测试失败：${error.message}`);
    } finally {
      button.disabled = false;
      button.textContent = "测试";
    }
  }

  function renderCodexConfig(codexConfig, codexSettings) {
    const codexModel = el("select");
    codexModel.ariaLabel = "Codex 模型";
    codexModel.append(new Option("跟随 Codex 默认模型", ""), ...codexSettings.models.map(({ id, name }) =>
      new Option(name.toLowerCase() === id.toLowerCase() ? name : `${name} · ${id}`, id)));
    codexModel.value = codexSettings.model;
    const codexEffort = document.createElement("select");
    codexEffort.ariaLabel = "Codex 推理强度";
    const renderCodexEfforts = () => {
      const selectedModel = codexSettings.models.find((model) => model.id === codexModel.value);
      const efforts = selectedModel?.reasoning_efforts || ["low", "medium", "high", "xhigh", "max"];
      codexEffort.replaceChildren(new Option("默认推理强度", ""),
        ...efforts.map(id => new Option(effortNames[id] || id, id)));
      codexEffort.value = efforts.includes(codexSettings.reasoning_effort)
        ? codexSettings.reasoning_effort
        : "";
    };
    codexModel.addEventListener("change", renderCodexEfforts);
    renderCodexEfforts();
    const saveCodexConfig = button("保存模型设置", async () => {
      await api("/api/codex-settings", {
        method: "PUT",
        body: JSON.stringify({ model: codexModel.value, reasoning_effort: codexEffort.value }),
      });
      toast("Codex 模型设置已保存");
      await Promise.all([loadProviderProfiles(), refreshHealth()]);
    });
    for (const field of [codexModel, codexEffort]) {
      const label = document.createElement("label");
      label.append(field.ariaLabel, field);
      codexConfig.append(label);
    }
    codexConfig.append(saveCodexConfig);
    enhanceChoices(codexConfig);
  }

  function loadProviderProfiles() {
    const list = $("#providerList");
    return loadSection(list, "模型档案", async () => {
      // Model discovery starts a local Codex process. Never block API cards on it.
      const config = el("div", null, "provider-card-config");
      loadSection(config, "Codex 模型", readCodexSettings,
        settings => renderCodexConfig(config, settings));
      const [profiles, engineStatus] = await Promise.all([api("/api/provider-profiles"), api("/api/chat-engine")]);
      return { profiles, engineStatus, codexConfig: config };
    }, renderProfiles);
  }

  function renderProfiles({ profiles, engineStatus, codexConfig }) {
    const list = $("#providerList");
    list.replaceChildren();
    function card(name, detail, active, testPath, activate, profile) {
      const node = el("article", null, active ? "provider-card active" : "provider-card");
      const header = el("header");
      header.append(el("strong", name));
      if (active) header.append(el("span", "当前使用"));
      node.append(header, el("p", detail));

      const actions = el("div", null, "provider-card-actions");
      if (profile) actions.append(button("编辑", () => editProviderProfile(profile)));
      else node.append(codexConfig);
      const test = button("测试", () => testProviderConnection(testPath, test));
      actions.append(test);
      if (!active) actions.append(button("设为当前", async () => {
        await activate();
        await Promise.all([loadProviderProfiles(), refreshHealth()]);
      }));
      if (profile) actions.append(button("删除", async () => {
        if (!confirm(`删除模型档案“${name}”？对应密钥也会从本机配置中移除。`)) return;
        await api(`/api/provider-profiles/${profile.id}`, { method: "DELETE" });
        resetProviderForm();
        await Promise.all([loadProviderProfiles(), refreshHealth()]);
      }));
      node.append(actions);
      list.append(node);
    }

    card("本机 Codex", "codex-cli · 使用本机登录\n共用 Runtime 的人格、记忆与会话",
      engineStatus.engine === "codex", "/api/provider/test?engine=codex",
      () => api("/api/chat-engine", { method: "PUT", body: JSON.stringify({ engine: "codex" }) }));
    if (!profiles.length) list.append(el("p", "还没有 API 模型档案。点「配置 API」添加。", "provider-note"));
    for (const profile of profiles) {
      const base = `/api/provider-profiles/${profile.id}`;
      const effort = profile.reasoning_effort || "供应商默认";
      const detail = `${profile.provider} · ${profile.model} · 推理 ${effort}\n${profile.api_base} · ${profile.has_api_key ? "密钥已保存" : "缺少密钥"}`;
      card(profile.name, detail, profile.is_active && engineStatus.engine === "api",
        base + "/test", () => api(base + "/activate", { method: "POST" }), profile);
    }
  }

  async function saveProviderProfile(event) {
    event.preventDefault();
    const profileId = $("#providerProfileId").value;
    const apiKey = $("#providerKeyInput").value;
    const payload = {
      name: $("#providerProfileName").value.trim(),
      provider: $("#providerType").value,
      model: $("#providerModelInput").value.trim(),
      api_base: $("#providerBaseInput").value.trim(),
      native_audio: $("#providerType").value === "openai-compatible" && $("#providerAudio").checked,
      reasoning_effort: $("#providerReasoningEffort").value,
      currency: $("#providerCurrency").value,
    };
    const prices = [["input_price", "#providerInputPrice"], ["cached_input_price", "#providerCachedPrice"], ["output_price", "#providerOutputPrice"]];
    for (const [key, selector] of prices) if ($(selector).value !== "") payload[key] = Number($(selector).value);
    if (apiKey) payload.api_key = apiKey;
    if (profileId) {
      await api(`/api/provider-profiles/${profileId}`, { method: "PATCH", body: JSON.stringify(payload) });
      await api(`/api/provider-profiles/${profileId}/activate`, { method: "POST" });
    } else {
      payload.api_key = apiKey;
      payload.activate = true;
      await api("/api/provider-profiles", { method: "POST", body: JSON.stringify(payload) });
    }
    resetProviderForm();
    visited.add("模型档案");
    selectPane();
    toast("模型档案已保存并启用");
    await Promise.all([loadProviderProfiles(), refreshHealth()]);
  }

  async function openProvider(pane) {
    closeSidebar();
    visited.clear();
    elements.providerDialog.showModal();
    selectPane(pane);
  }

  elements.billingIndicator.addEventListener("click", () => openProvider("用量预算").catch((error) => toast(error.message)));
  $("#openProvider").addEventListener("click", () => openProvider().catch((error) => toast(error.message)));
  $("#closeProvider").addEventListener("click", () => elements.providerDialog.close());
  $("#providerForm").addEventListener("submit", (event) => saveProviderProfile(event).catch((error) => toast(error.message)));
  $("#resetProviderForm").addEventListener("click", resetProviderForm);
  $("#providerPreset").addEventListener("change", () => {
    applyProviderPreset();
    refreshProviderModels({ silent: true });
  });
  $("#refreshProviderModels").addEventListener("click", () => refreshProviderModels());
  $("#providerBaseInput").addEventListener("blur", () => refreshProviderModels({ silent: true }));
  $("#providerKeyInput").addEventListener("blur", () => refreshProviderModels({ silent: true }));
  $("#providerModelInput").addEventListener("change", resetModelPrices);
  $("#providerBaseInput").addEventListener("change", resetModelPrices);
  $("#providerCurrency").addEventListener("change", resetModelPrices);
  $("#providerModelSelect").addEventListener("change", syncProviderModel);

  return { openProvider, loadBilling };
}
