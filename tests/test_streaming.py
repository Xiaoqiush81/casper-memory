import asyncio
import json

import httpx
import pytest

from app.services.streaming import _output, preview_sink, read_completion


def test_preview_hides_fragmented_control_messages():
    visible = []
    token = _output.set(visible.append)
    try:
        for text in (' {"action":"delegate"}', "SEARCH_HISTORY: 旧事", "你好，猪咪\nMEMORY_CANDIDATE: {}"):
            emit = preview_sink()
            for char in text:
                emit(char)
        assert "".join(visible) == "你好，猪咪"
    finally:
        _output.reset(token)


def test_stream_keeps_usage_and_rejects_interrupted_answers():
    def read(*events):
        body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
        return asyncio.run(read_completion(httpx.Response(200, text=body), visible.append))

    visible = []
    delta = {"choices": [{"delta": {"content": "风", "reasoning_content": "内部"}}]}
    usage = {"prompt_cache_hit_tokens": 42}
    result = read(delta, {"choices": [{"finish_reason": "stop"}]}, {"choices": [], "usage": usage})
    assert result["usage"] == usage
    final = {"output_text": "雨", "usage": {"input_tokens": 20}}
    assert read({"type": "response.output_text.delta", "delta": "雨"},
                {"type": "response.completed", "response": final}) == final
    assert visible == ["风", "雨"]
    with pytest.raises(RuntimeError):
        read(delta)
