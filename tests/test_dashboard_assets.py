from pathlib import Path

STATIC = Path(__file__).parents[1] / "app" / "static"


def _frontend_scripts() -> str:
    return "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted(STATIC.glob("*.js"))
    )


def test_health_count_drives_memory_indicator() -> None:
    script = _frontend_scripts()

    assert "`记忆 ${health.counts.memories}`" in script


def test_codex_connection_test_has_visible_pending_and_failure_states() -> None:
    script = _frontend_scripts()

    assert 'codexTest.textContent = "正在测试"' in script
    assert "测试失败：${error.message}" in script


def test_chat_basics_are_wired_into_dashboard() -> None:
    script = _frontend_scripts()
    html = (STATIC / "index.html").read_text(encoding="utf-8")

    assert 'id="renameConversation"' in html
    assert 'id="providerModelSelect"' in html
    assert "setProviderModels(result.models" in script
    assert 'id="providerReasoningEffort"' in html
    assert 'message.metadata?.model' in script
    assert 'api("/api/provider-models"' in script
    assert 'api("/api/codex-settings"' in script


def test_chat_scroll_container_is_height_constrained() -> None:
    styles = (STATIC / "styles.css").read_text(encoding="utf-8")

    assert ".chat-panel" in styles and "min-height: 0; overflow: hidden" in styles
    assert ".messages { min-height: 0;" in styles
    assert "touch-action: pan-y" in styles
