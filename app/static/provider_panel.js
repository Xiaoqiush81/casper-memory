const PRICE_FIELDS = ["#providerInputPrice", "#providerCachedPrice", "#providerOutputPrice"];

export function initProviderPanel({ $, api, state, elements, toast, closeSidebar, refreshHealth }) {
  function applyKnownModelPrice() {
    const official = /^https:\/\/api\.openai\.com(?:\/|$)/i.test($("#providerBaseInput").value.trim());
    const prices = official && $("#providerCurrency").value === "USD"
      ? state.modelPrices?.[$("#providerModelInput").value.trim()] : null;
    PRICE_FIELDS.forEach((selector, index) => {
      $(selector).placeholder = prices ? `参考估价 ${prices[index]} / 百万 tokens` : "未定价，请填写单价";
    });
  }

  function resetModelPrices() {
    PRICE_FIELDS.forEach((selector) => { $(selector).value = ""; });
    applyKnownModelPrice();
  }

  $("#billingGroup").addEventListener("change", () => loadBilling().catch(error => toast(error.message)));

  async function loadBilling() {
    const group = $("#billingGroup").value;
    const bill = await api(group ? "/api/billing?group=" + group : "/api/billing");
    const rows = $("#billingRows");
    rows.hidden = !group;
    rows.replaceChildren(...bill.groups.map(item => {
      const line = document.createElement("p");
      const cny = item.estimated_cost_cny ? " · ¥" + item.estimated_cost_cny.toFixed(5) : "";
      const pending = item.unpriced_requests ? " · 待定价 " + item.unpriced_requests : "";
      line.textContent = `${item.label} · ${item.requests} 次 · ${item.estimated_cost_usd.toFixed(5)}${cny}${pending} · 输入 ${item.input_tokens}（缓存 ${item.cached_input_tokens}）/ 输出 ${item.output_tokens}`;
      return line;
    }));
    state.modelPrices = bill.model_prices;
    applyKnownModelPrice();
    $("#billingPeriod").value = bill.monthly ? "month" : "all";
    $("#billingStop").value = bill.stop_at_budget ? "stop" : "warn";
    const warning = bill.remaining_usd === 0 ? "预算已用完" :
      bill.budget_usd && bill.estimated_cost_usd >= bill.budget_usd * 0.8 ? "预算已用 ≥80%" : "";
    const used = Number(bill.estimated_cost_usd).toFixed(4);
    const remaining = bill.remaining_usd == null ? "未设额度" : `剩 $${Number(bill.remaining_usd).toFixed(2)}`;
    $("#billingWarning").hidden = !warning;
    $("#billingWarning").textContent = warning;
    elements.billingIndicator.textContent = warning || `计费 $${Number(bill.estimated_cost_usd).toFixed(2)}`;
    const cache = `${(Number(bill.cache_hit_rate) * 100).toFixed(1)}% 缓存命中`;
    const cny = Number(bill.estimated_cost_cny) ? ` · ¥${Number(bill.estimated_cost_cny).toFixed(4)}` : "";
    const tokens = `输入 ${Number(bill.input_tokens || 0).toLocaleString()}（缓存 ${Number(bill.cached_input_tokens || 0).toLocaleString()}）/ 输出 ${Number(bill.output_tokens || 0).toLocaleString()}`;
    $("#billingSummary").textContent = `${bill.monthly ? "本月" : "累计"} ${bill.requests} 次 · 已估 $${used}${cny} · ${remaining} · ${cache} · ${tokens}${bill.unpriced_requests ? ` · ${bill.unpriced_requests} 次待定价` : ""}`;
    $("#billingBudget").value = bill.budget_usd ?? "";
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

  function applyProviderPreset() {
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
    $("#providerProfileId").value = profile.id;
    $("#providerProfileName").value = profile.name;
    $("#providerPreset").value = "custom";
    $("#providerType").value = profile.provider;
    $("#providerModelInput").value = profile.model;
    setProviderModels([profile.model], profile.model);
    $("#providerBaseInput").value = profile.api_base;
    $("#providerKeyInput").value = "";
    $("#providerKeyInput").required = false;
    $("#providerReasoningEffort").value = profile.reasoning_effort || "";
    $("#providerCurrency").value = profile.currency || "USD";
    $("#providerInputPrice").value = profile.input_price ?? "";
    $("#providerCachedPrice").value = profile.cached_input_price ?? "";
    $("#providerOutputPrice").value = profile.output_price ?? "";
    $("#providerPresetHint").textContent = "正在编辑已保存档案；留空 API Key 会保留原密钥。";
    $("#providerProfileName").focus();
    refreshProviderModels({ silent: true });
  }

  async function testProviderConnection(profileId, button) {
    button.disabled = true;
    button.textContent = "正在测试";
    try {
      const result = await api(`/api/provider-profiles/${profileId}/test`, { method: "POST" });
      toast(`已接通 ${result.provider} · ${result.model}`);
    } finally {
      button.disabled = false;
      button.textContent = "测试";
    }
  }

  async function loadProviderProfiles() {
    const [profiles, engineStatus, codexSettings] = await Promise.all([
      api("/api/provider-profiles"),
      api("/api/chat-engine"),
      api("/api/codex-settings"),
    ]);
    const list = $("#providerList");
    list.replaceChildren();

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
    codexDetail.style.whiteSpace = "pre-line";
    const codexConfig = document.createElement("div");
    codexConfig.className = "provider-card-config";
    const codexModel = document.createElement("select");
    codexModel.ariaLabel = "Codex 模型";
    const defaultModel = document.createElement("option");
    defaultModel.value = "";
    defaultModel.textContent = "跟随 Codex 默认模型";
    codexModel.append(defaultModel, ...codexSettings.models.map((model) => {
      const option = document.createElement("option");
      option.value = model.id;
      option.textContent = model.name === model.id ? model.name : `${model.name} · ${model.id}`;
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
        option.textContent = `推理 ${effort}`;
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
    codexConfig.append(codexModel, codexEffort, saveCodexConfig);
    const codexActions = document.createElement("div");
    codexActions.className = "provider-card-actions";
    const codexTest = document.createElement("button");
    codexTest.className = "ghost";
    codexTest.textContent = "测试";
    codexTest.addEventListener("click", async () => {
      codexTest.disabled = true;
      codexTest.textContent = "正在测试";
      try {
        const result = await api("/api/provider/test?engine=codex", { method: "POST" });
        toast(`已接通 ${result.provider} · ${result.model}`);
      } catch (error) {
        toast(`测试失败：${error.message}`);
      } finally {
        codexTest.disabled = false;
        codexTest.textContent = "测试";
      }
    });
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
    list.append(codexCard);

    if (!profiles.length) {
      const empty = document.createElement("p");
      empty.className = "provider-note";
      empty.textContent = "还没有 API 模型档案。下面可以存一只新的打工器官咪。";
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
      detail.style.whiteSpace = "pre-line";
      const actions = document.createElement("div");
      actions.className = "provider-card-actions";
      const edit = document.createElement("button");
      edit.className = "ghost";
      edit.textContent = "编辑";
      edit.addEventListener("click", () => editProviderProfile(profile));
      const test = document.createElement("button");
      test.className = "ghost";
      test.textContent = "测试";
      test.addEventListener("click", () => testProviderConnection(profile.id, test).catch((error) => toast(error.message)));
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
    toast("模型档案已保存并启用");
    await Promise.all([loadProviderProfiles(), refreshHealth()]);
  }

  async function openProvider() {
    await Promise.all([loadProviderProfiles(), loadBilling()]);
    closeSidebar();
    elements.providerDialog.showModal();
  }

  elements.billingIndicator.addEventListener("click", () => openProvider().catch((error) => toast(error.message)));
  $("#openProvider").addEventListener("click", () => openProvider().catch((error) => toast(error.message)));
  $("#closeProvider").addEventListener("click", () => elements.providerDialog.close());
  $("#providerForm").addEventListener("submit", (event) => saveProviderProfile(event).catch((error) => toast(error.message)));
  $("#billingForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const raw = $("#billingBudget").value;
    await api("/api/billing", { method: "PUT", body: JSON.stringify({ budget_usd: raw ? Number(raw) : null, monthly: $("#billingPeriod").value === "month", stop_at_budget: $("#billingStop").value === "stop" }) });
    await loadBilling();
    toast("计费额度已保存");
  });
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
