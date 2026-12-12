const FONT_STACKS = {
  sans: 'Inter, "SF Pro Text", "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif',
  rounded: '"SF Pro Rounded", "Hiragino Maru Gothic ProN", "PingFang SC", "Microsoft YaHei UI", ui-rounded, system-ui, sans-serif',
  serif: '"Source Han Serif SC", "Noto Serif SC", "Songti SC", Georgia, Cambria, serif',
  mono: '"Cascadia Code", "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
};

const CHAT_WIDTHS = { compact: "720px", standard: "860px", wide: "1040px" };
const DENSITY_GAPS = { compact: "14px", comfortable: "22px", spacious: "30px" };

const DEFAULT_STYLE = {
  font_family: "sans",
  font_size: 15,
  chat_width: "standard",
  density: "comfortable",
  bubble_style: "classic",
  surface_style: "ambient",
};

const THEME_PRESETS = {
  mansion: {
    name: "宅邸夜灯",
    tokens: {
      ...DEFAULT_STYLE,
      background: "#0d0d10", panel: "#17171b", panel_soft: "#222127", text: "#f7f2eb",
      muted: "#aaa5a0", accent: "#ee9877", accent_strong: "#ffb08d", secondary: "#78b8ae",
      user_bubble: "#e99b79", radius: 18, surface_style: "ambient", bubble_style: "classic",
    },
  },
  cream: {
    name: "奶油晨光",
    tokens: {
      ...DEFAULT_STYLE,
      background: "#f2ebe1", panel: "#faf6ef", panel_soft: "#ebe1d3", text: "#302a27",
      muted: "#756b64", accent: "#c26c56", accent_strong: "#d6826b", secondary: "#5e8b82",
      user_bubble: "#c97962", radius: 20, font_family: "serif", surface_style: "solid", bubble_style: "soft",
    },
  },
  ocean: {
    name: "深海玻璃",
    tokens: {
      ...DEFAULT_STYLE,
      background: "#07131c", panel: "#0e202c", panel_soft: "#17303d", text: "#edf7f8",
      muted: "#91aab1", accent: "#55a8c7", accent_strong: "#79c8df", secondary: "#a677c4",
      user_bubble: "#4f9bb7", radius: 16, surface_style: "glass", bubble_style: "soft",
    },
  },
  sakura: {
    name: "樱雾奶霜",
    tokens: {
      ...DEFAULT_STYLE,
      background: "#fbf4f6", panel: "#ffffff", panel_soft: "#f4e6ea", text: "#35282d",
      muted: "#846d75", accent: "#d97895", accent_strong: "#e892ac", secondary: "#7ca8a1",
      user_bubble: "#df849f", radius: 22, font_family: "rounded", surface_style: "ambient", bubble_style: "soft",
    },
  },
  forest: {
    name: "苔藓书房",
    tokens: {
      ...DEFAULT_STYLE,
      background: "#0e1512", panel: "#15201b", panel_soft: "#1e2d26", text: "#eef3ee",
      muted: "#95a89d", accent: "#c9a66b", accent_strong: "#dec087", secondary: "#6eb394",
      user_bubble: "#bfa06a", radius: 16, font_family: "serif", surface_style: "ambient", bubble_style: "outline",
    },
  },
  minimal: {
    name: "极简纯白",
    tokens: {
      ...DEFAULT_STYLE,
      background: "#ffffff", panel: "#f7f7f8", panel_soft: "#efefef", text: "#18181b",
      muted: "#71717a", accent: "#18181b", accent_strong: "#3f3f46", secondary: "#0f766e",
      user_bubble: "#27272a", radius: 14, surface_style: "solid", bubble_style: "flat",
    },
  },
};

const THEME_COLOR_FIELDS = {
  background: "#themeBackground", panel: "#themePanel", panel_soft: "#themePanelSoft",
  text: "#themeText", muted: "#themeMuted", accent: "#themeAccent",
  accent_strong: "#themeAccentStrong", secondary: "#themeSecondary", user_bubble: "#themeUserBubble",
};

const THEME_SELECT_FIELDS = {
  font_family: "#themeFontFamily",
  bubble_style: "#themeBubbleStyle",
  surface_style: "#themeSurfaceStyle",
  chat_width: "#themeChatWidth",
  density: "#themeDensity",
};

function downloadJson(data, filename) {
  const blob = new Blob([`${JSON.stringify(data, null, 2)}\n`], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  link.click();
  URL.revokeObjectURL(link.href);
}

export function initThemeAndPersonality({ $, api, elements, toast, closeSidebar }) {
  async function loadPersonality() {
    const payload = await api("/api/personality");
    elements.personalityPath.value = payload.path;
    elements.personalityEditor.value = JSON.stringify(payload.document, null, 2);
  }

  async function openPersonality() {
    await loadPersonality();
    closeSidebar();
    elements.personalityDialog.showModal();
  }

  async function savePersonality(event) {
    event.preventDefault();
    let doc;
    try {
      doc = JSON.parse(elements.personalityEditor.value);
    } catch (error) {
      toast(`JSON 格式错误：${error.message}`);
      return;
    }
    const payload = await api("/api/personality", {
      method: "PUT",
      body: JSON.stringify(doc),
    });
    elements.personalityPath.value = payload.path;
    elements.personalityEditor.value = JSON.stringify(payload.document, null, 2);
    toast("人格文件已保存并同步");
  }

  function exportPersonality() {
    try {
      downloadJson(JSON.parse(elements.personalityEditor.value), "casper-personality.json");
    } catch (error) {
      toast(`JSON 格式错误：${error.message}`);
    }
  }

  function applyThemeDocument(theme) {
    const tokens = { ...DEFAULT_STYLE, ...(theme.tokens || {}) };
    const root = document.documentElement;
    for (const [key, selector] of Object.entries(THEME_COLOR_FIELDS)) {
      root.style.setProperty(`--${key.replaceAll("_", "-")}`, tokens[key]);
      const input = $(selector);
      if (input) input.value = tokens[key];
    }
    for (const [key, selector] of Object.entries(THEME_SELECT_FIELDS)) {
      const select = $(selector);
      if (select) select.value = tokens[key];
    }
    root.style.setProperty("--teal", tokens.secondary);
    root.style.setProperty("--radius", `${tokens.radius}px`);
    root.style.setProperty("--font-stack", FONT_STACKS[tokens.font_family] || FONT_STACKS.sans);
    root.style.setProperty("--font-size", `${tokens.font_size}px`);
    root.style.setProperty("--chat-max-width", CHAT_WIDTHS[tokens.chat_width] || CHAT_WIDTHS.standard);
    root.style.setProperty("--msg-gap", DENSITY_GAPS[tokens.density] || DENSITY_GAPS.comfortable);
    root.dataset.bubbleStyle = tokens.bubble_style;
    root.dataset.surfaceStyle = tokens.surface_style;

    const rgb = tokens.background.match(/[a-f\d]{2}/gi).map((value) => parseInt(value, 16));
    const luminance = (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255;
    const lightTheme = luminance > 0.58;
    root.style.colorScheme = lightTheme ? "light" : "dark";
    root.style.setProperty("--line", lightTheme ? "rgba(48, 42, 39, 0.13)" : "rgba(255, 255, 255, 0.09)");

    const bubbleRgb = tokens.user_bubble.match(/[a-f\d]{2}/gi).map((value) => parseInt(value, 16));
    const bubbleLum = (0.2126 * bubbleRgb[0] + 0.7152 * bubbleRgb[1] + 0.0722 * bubbleRgb[2]) / 255;
    root.style.setProperty("--user-bubble-text", bubbleLum > 0.55 ? "#1c1614" : "#ffffff");

    const accentRgb = tokens.accent.match(/[a-f\d]{2}/gi).map((value) => parseInt(value, 16));
    const accentLum = (0.2126 * accentRgb[0] + 0.7152 * accentRgb[1] + 0.0722 * accentRgb[2]) / 255;
    root.style.setProperty("--accent-text", accentLum > 0.55 ? "#1c1614" : "#ffffff");

    document.querySelector('meta[name="theme-color"]').content = tokens.background;
    if ($("#themeName")) $("#themeName").value = theme.name;
    if ($("#themeRadius")) $("#themeRadius").value = tokens.radius;
    if ($("#themeRadiusValue")) $("#themeRadiusValue").value = `${tokens.radius}px`;
    if ($("#themeFontSize")) $("#themeFontSize").value = tokens.font_size;
    if ($("#themeFontSizeValue")) $("#themeFontSizeValue").value = `${tokens.font_size}px`;
  }

  function themeFromForm() {
    const tokens = {};
    for (const [key, selector] of Object.entries(THEME_COLOR_FIELDS)) tokens[key] = $(selector).value;
    for (const [key, selector] of Object.entries(THEME_SELECT_FIELDS)) tokens[key] = $(selector).value;
    tokens.radius = Number($("#themeRadius").value);
    tokens.font_size = Number($("#themeFontSize").value);
    return { version: 1, name: $("#themeName").value.trim(), tokens };
  }

  async function loadTheme() {
    const payload = await api("/api/theme");
    applyThemeDocument(payload.document);
    return payload.document;
  }

  async function openTheme() {
    await loadTheme();
    closeSidebar();
    elements.themeDialog.showModal();
  }

  async function saveTheme(event) {
    event.preventDefault();
    const payload = await api("/api/theme", { method: "PUT", body: JSON.stringify(themeFromForm()) });
    applyThemeDocument(payload.document);
    toast(`主题“${payload.document.name}”已住进宅邸`);
  }

  $("#openPersonality").addEventListener("click", () => openPersonality().catch((error) => toast(error.message)));
  $("#closePersonality").addEventListener("click", () => elements.personalityDialog.close());
  $("#personalityForm").addEventListener("submit", (event) => savePersonality(event).catch((error) => toast(error.message)));
  $("#exportPersonality").addEventListener("click", exportPersonality);
  $("#personalityImport").addEventListener("change", async (event) => {
    const [file] = event.target.files;
    if (!file) return;
    try {
      const doc = JSON.parse(await file.text());
      elements.personalityEditor.value = JSON.stringify(doc, null, 2);
      toast("人格文件已载入；确认后点击保存并同步");
    } catch (error) {
      toast(`无法读取人格文件：${error.message}`);
    } finally {
      event.target.value = "";
    }
  });

  $("#openTheme").addEventListener("click", () => openTheme().catch((error) => toast(error.message)));
  $("#closeTheme").addEventListener("click", () => loadTheme().finally(() => elements.themeDialog.close()));
  $("#themeForm").addEventListener("submit", (event) => saveTheme(event).catch((error) => toast(error.message)));
  $("#exportTheme").addEventListener("click", () => {
    const theme = themeFromForm();
    downloadJson(theme, `${theme.name || "casper-theme"}.json`);
  });
  for (const button of document.querySelectorAll("[data-theme-preset]")) {
    button.addEventListener("click", () => {
      const preset = THEME_PRESETS[button.dataset.themePreset];
      if (preset) applyThemeDocument(preset);
    });
  }
  const preview = () => applyThemeDocument(themeFromForm());
  for (const selector of Object.values(THEME_COLOR_FIELDS)) $(selector).addEventListener("input", preview);
  for (const selector of Object.values(THEME_SELECT_FIELDS)) $(selector).addEventListener("change", preview);
  $("#themeRadius").addEventListener("input", preview);
  $("#themeFontSize").addEventListener("input", preview);
  $("#themeImport").addEventListener("change", async (event) => {
    const [file] = event.target.files;
    if (!file) return;
    try {
      const doc = JSON.parse(await file.text());
      applyThemeDocument(doc);
      toast("主题已载入；确认后点击保存");
    } catch (error) {
      toast(`无法读取主题：${error.message}`);
    } finally {
      event.target.value = "";
    }
  });
  elements.themeDialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    loadTheme().finally(() => elements.themeDialog.close());
  });

  return { loadTheme };
}
