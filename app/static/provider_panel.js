import { panel, loadSection } from "./panels.js?v=79";
import { enhanceChoices } from "./choices.js?v=77";
import { $, api, toast, effortNames } from "./ui.js";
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
    const options = models.map((model) => {
      const option = document.createElement("option");
      option.value = model;
      option.textContent = model;
      return option;
    });
    const manual = document.createElement("option");
    manual.value = "__manual__";
    manual.textContent = "手动填写模型 ID…";
    const select = $("#providerModelSelect");
    select.replaceChildren(...options, manual);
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
    const codexModel = document.createElement("select");
    codexModel.ariaLabel = "Codex 模型";
    const defaultModel = document.createElement("option");
    defaultModel.value = "";
    defaultModel.textContent = "跟随 Codex 默认模型";
    codexModel.append(defaultModel, ...codexSettings.models.map((model) => {
      const option = document.createElement("option");
      option.value = model.id;
      option.textContent = model.name.toLowerCase() === model.id.toLowerCase() ? model.name : `${model.name} · ${model.id}`;
      return option;
    }));
    codexModel.value = codexSettings.model;
    const codexEffort = document.createElement("select");
    codexEffort.ariaLabel = "Codex 推理强度";
    const renderCodexEfforts = () => {
      const selectedModel = codexSettings.models.find((model) => model.id === codexModel.value);
      const efforts = selectedModel?.reasoning_efforts || ["low", "medium", "high", "xhigh", "max"];
      const defaultEffort = document.createElement("option");
      defaultEffort.value = "";
      defaultEffort.textContent = "默认推理强度";
      codexEffort.replaceChildren(defaultEffort, ...efforts.map((effort) => {
        const option = document.createElement("option");
        option.value = effort;
        option.textContent = effortNames[effort] || effort;
        return option;
      }));
      codexEffort.value = efforts.includes(codexSettings.reasoning_effort)
        ? codexSettings.reasoning_effort
        : "";
    };
    codexModel.addEventListener("change", renderCodexEfforts);
    renderCodexEfforts();
    const saveCodexConfig = document.createElement("button");
    saveCodexConfig.className = "ghost";
    saveCodexConfig.textContent = "保存模型设置";
    saveCodexConfig.addEventListener("click", async () => {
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

  // Share only outstanding reads. Do not cache editable settings between visits.
  let catalogRequest;
  function readCodexSettings() {
    catalogRequest ??= api("/api/codex-settings").finally(() => { catalogRequest = null; });
    return catalogRequest;
  }

  function loadProviderProfiles() {
    const list = $("#providerList");
    return loadSection(list, "模型档案", async () => {
      // Model discovery starts a local Codex process. Never block API cards on it.
      const config = document.createElement("div");
      config.className = "provider-card-config";
      loadSection(config, "Codex 模型", readCodexSettings,
        settings => renderCodexConfig(config, settings));
      const [profiles, engineStatus] = await Promise.all([api("/api/provider-profiles"), api("/api/chat-engine")]);
      return { profiles, engineStatus, codexConfig: config };
    }, renderProfiles);
  }

  function renderProfiles({ profiles, engineStatus, codexConfig }) {
    const list = $("#providerList");
    const codexCard = document.createElement("article");
    codexCard.className = `provider-card${engineStatus.engine === "codex" ? " active" : ""}`;
    const codexHeader = document.createElement("header");
    const codexName = document.createElement("strong");
    codexName.textContent = "本机 Codex";
    codexHeader.append(codexName);
    if (engineStatus.engine === "codex") {
      const active = document.createElement("span");
      active.textContent = "当前使用";
      codexHeader.append(active);
    }
    const codexDetail = document.createElement("p");
    codexDetail.textContent = "codex-cli · 使用本机登录\n共用 Runtime 的人格、记忆与会话";
    const codexActions = document.createElement("div");
    codexActions.className = "provider-card-actions";
    const codexTest = document.createElement("button");
    codexTest.className = "ghost";
    codexTest.textContent = "测试";
    codexTest.addEventListener("click", () => testProviderConnection("/api/provider/test?engine=codex", codexTest));
    codexActions.append(codexTest);
    if (engineStatus.engine !== "codex") {
      const activate = document.createElement("button");
      activate.className = "ghost";
      activate.textContent = "设为当前";
      activate.addEventListener("click", async () => {
        await api("/api/chat-engine", { method: "PUT", body: JSON.stringify({ engine: "codex" }) });
        await Promise.all([loadProviderProfiles(), refreshHealth()]);
      });
      codexActions.append(activate);
    }
    codexCard.append(codexHeader, codexDetail, codexConfig, codexActions);
    list.replaceChildren(codexCard);

    if (!profiles.length) {
      const empty = document.createElement("p");
      empty.className = "provider-note";
      empty.textContent = "还没有 API 模型档案。点「配置 API」添加。";
      list.append(empty);
    }
    for (const profile of profiles) {
      const card = document.createElement("article");
      const isCurrent = profile.is_active && engineStatus.engine === "api";
      card.className = `provider-card${isCurrent ? " active" : ""}`;
      const header = document.createElement("header");
      const name = document.createElement("strong");
      name.textContent = profile.name;
      header.append(name);
      if (isCurrent) {
        const active = document.createElement("span");
        active.textContent = "当前使用";
        header.append(active);
      }
      const detail = document.createElement("p");
      const effort = profile.reasoning_effort || "供应商默认";
      detail.textContent = `${profile.provider} · ${profile.model} · 推理 ${effort}\n${profile.api_base} · ${profile.has_api_key ? "密钥已保存" : "缺少密钥"}`;
      const actions = document.createElement("div");
      actions.className = "provider-card-actions";
      const edit = document.createElement("button");
      edit.className = "ghost";
      edit.textContent = "编辑";
      edit.addEventListener("click", () => editProviderProfile(profile));
      const test = document.createElement("button");
      test.className = "ghost";
      test.textContent = "测试";
      test.addEventListener("click", () => testProviderConnection(`/api/provider-profiles/${profile.id}/test`, test));
      actions.append(edit, test);
      if (!isCurrent) {
        const activate = document.createElement("button");
        activate.className = "ghost";
        activate.textContent = "设为当前";
        activate.addEventListener("click", async () => {
          await api(`/api/provider-profiles/${profile.id}/activate`, { method: "POST" });
          await Promise.all([loadProviderProfiles(), refreshHealth()]);
        });
        actions.append(activate);
      }
      const remove = document.createElement("button");
      remove.className = "ghost";
      remove.textContent = "删除";
      remove.addEventListener("click", async () => {
        if (!confirm(`删除模型档案“${profile.name}”？对应密钥也会从本机配置中移除。`)) return;
        await api(`/api/provider-profiles/${profile.id}`, { method: "DELETE" });
        resetProviderForm();
        await Promise.all([loadProviderProfiles(), refreshHealth()]);
      });
      actions.append(remove);
      card.append(header, detail, actions);
      list.append(card);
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
