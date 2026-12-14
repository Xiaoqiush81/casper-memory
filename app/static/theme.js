import { panel, loadSection } from "./panels.js?v=79";
import { $, api, toast, downloadJson } from "./ui.js";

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
  lagoon: {
    name: "晴氧湾",
    tokens: {
      ...DEFAULT_STYLE,
      background: "#d9faff", panel: "#f7feff", panel_soft: "#e3f7fb", text: "#073e56",
      muted: "#315e6d", accent: "#41c7ec", accent_strong: "#a1f5fb", secondary: "#087669",
      user_bubble: "#c7f6bc", radius: 24, font_family: "rounded", surface_style: "lagoon",
    },
  },
  aero: {
    name: "水色未来 · 2003",
    tokens: {
      ...DEFAULT_STYLE,
      background: "#e1ebfb", panel: "#f7faff", panel_soft: "#e5eefb", text: "#243c62",
      muted: "#465e80", accent: "#79b2ec", accent_strong: "#b3eaf8", secondary: "#365f8b",
      user_bubble: "#c2e4ff", radius: 24, font_family: "rounded", surface_style: "aero",
    },
  },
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
      background: "#ffffff", panel: "#ffffff", panel_soft: "#f2f2f2", text: "#151515",
      muted: "#71717a", accent: "#18181b", accent_strong: "#3f3f46", secondary: "#0f766e",
      user_bubble: "#efefef", radius: 24, font_size: 16, surface_style: "solid", bubble_style: "flat",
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

function brightness(color) {
  const [r, g, b] = color.match(/[a-f\d]{2}/gi).map(value => parseInt(value, 16));
  return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
}

export function initTheme({ elements, closeSidebar }) {
  const selectPane = panel(elements.themeDialog, ["预设", "排版", "配色", "环境", "CSS"]);

  const editor = $("#themeCss");
  const enabled = $("#cssEnabled");
  const sheet = $("#customCss");
  const recovery = new URLSearchParams(location.search).has("no-css");
  let saved, themeRequest;

  function previewCss() {
    $("#cssRecovery").hidden = !recovery || enabled.checked;
    const css = enabled.checked ? editor.value : "";
    if (sheet.textContent !== css) sheet.textContent = css;
  }

  function applyThemeDocument(theme) {
    editor.value = theme.custom_css ?? "";
    enabled.checked = theme.css_enabled !== false;
    previewCss();
    const tokens = { ...DEFAULT_STYLE, ...(theme.tokens || {}) };
    const root = document.documentElement;
    const style = $("#themeTokens").sheet.cssRules[0].style;
    for (const [key, selector] of Object.entries(THEME_COLOR_FIELDS)) {
      style.setProperty(`--${key.replaceAll("_", "-")}`, tokens[key]);
      const input = $(selector);
      if (input) input.value = tokens[key];
    }
    for (const [key, selector] of Object.entries(THEME_SELECT_FIELDS)) {
      const select = $(selector);
      if (select) select.value = tokens[key];
    }
    style.setProperty("--teal", tokens.secondary);
    style.setProperty("--radius", `${tokens.radius}px`);
    style.setProperty("--font-stack", FONT_STACKS[tokens.font_family] || FONT_STACKS.sans);
    style.setProperty("--font-size", `${tokens.font_size}px`);
    style.setProperty("--chat-max-width", CHAT_WIDTHS[tokens.chat_width] || CHAT_WIDTHS.standard);
    style.setProperty("--msg-gap", DENSITY_GAPS[tokens.density] || DENSITY_GAPS.comfortable);
    root.dataset.bubbleStyle = tokens.bubble_style;
    root.dataset.surfaceStyle = tokens.surface_style;
    root.toggleAttribute("data-aero", ["aero", "lagoon"].includes(tokens.surface_style));

    const lightTheme = brightness(tokens.background) > 0.58;
    style.colorScheme = lightTheme ? "light" : "dark";
    style.setProperty("--line", lightTheme ? "rgba(48, 42, 39, 0.13)" : "rgba(255, 255, 255, 0.09)");
    for (const key of ["user_bubble", "accent"]) {
      const foreground = brightness(tokens[key]) > 0.55 ? "#1c1614" : "#ffffff";
      style.setProperty(`--${key.replaceAll("_", "-")}-text`, foreground);
    }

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
    return { version: 1, name: $("#themeName").value.trim(), tokens, custom_css: editor.value, css_enabled: enabled.checked };
  }

  // Only the last server-confirmed appearance, never chats or unsaved previews.
  const themeCache = "casper-theme-document";
  function acceptTheme(document) {
    try { localStorage.setItem(themeCache, JSON.stringify(document)); } catch { /* Optional cache. */ }
    saved = recovery ? { ...document, css_enabled: false } : document;
    applyThemeDocument(saved);
  }
  try {
    const cached = JSON.parse(localStorage.getItem(themeCache));
    if (cached && typeof cached.name === "string" && cached.tokens && typeof cached.tokens === "object") {
      saved = recovery ? { ...cached, css_enabled: false } : cached;
      applyThemeDocument(saved);
    }
  } catch { /* Missing, corrupt or unavailable storage falls back to the server. */ }

  async function loadTheme() {
    const payload = await readTheme();
    if (!elements.themeDialog.open) acceptTheme(payload.document);
    return saved;
  }

  function readTheme() {
    themeRequest ??= api("/api/theme").finally(() => { themeRequest = null; });
    return themeRequest;
  }

  async function openTheme() {
    closeSidebar();
    selectPane();
    elements.themeDialog.showModal();
    await loadSection($("#themeForm"), "装扮", readTheme, payload => acceptTheme(payload.document));
  }

  async function saveTheme(event) {
    event.preventDefault();
    const payload = await api("/api/theme", { method: "PUT", body: JSON.stringify(themeFromForm()) });
    acceptTheme(payload.document);
    toast(`主题“${payload.document.name}”已住进宅邸`);
  }

  $("#openTheme").addEventListener("click", () => openTheme().catch((error) => toast(error.message)));
  $("#closeTheme").addEventListener("click", () => elements.themeDialog.close());
  elements.themeDialog.addEventListener("close", () => saved && applyThemeDocument(saved));
  editor.addEventListener("input", previewCss);
  enabled.addEventListener("change", previewCss);
  $("#themeForm").addEventListener("submit", (event) => saveTheme(event).catch((error) => toast(error.message)));
  $("#exportTheme").addEventListener("click", () => {
    const theme = themeFromForm();
    downloadJson(theme, `${theme.name || "casper-theme"}.json`);
  });
  for (const button of document.querySelectorAll("[data-theme-preset]")) {
    button.addEventListener("click", () => {
      const preset = THEME_PRESETS[button.dataset.themePreset];
      if (preset) applyThemeDocument({ ...preset, custom_css: editor.value, css_enabled: enabled.checked });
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
      if (typeof doc.name !== "string" || !doc.tokens || typeof (doc.custom_css ?? "") !== "string") {
        throw new Error("请选择小家导出的主题 JSON");
      }
      if (recovery) doc.css_enabled = false;
      applyThemeDocument(doc);
      toast("主题已载入；确认后点击保存");
    } catch (error) {
      toast(`无法读取主题：${error.message}`);
    } finally {
      event.target.value = "";
    }
  });

  return { loadTheme };
}
