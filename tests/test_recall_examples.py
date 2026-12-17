"""Small, synthetic ranking check. Never use personal transcripts as fixtures."""

import pytest

from app.config import get_settings
from app.db import initialize
from app.services import recall
from app.services.conversation_history import (
    append_user_message,
    create_conversation,
    recent_history,
)
from app.services.semantic import Encoder
from app.services.turn_context import prepare_context

DOCS = [
    "头像决定改为海月。",
    "明天要交的作业是数学。",
    "配色方案已经定好了。",
    "相册里的旅行照片放在云盘。",
    "周五要去口腔门诊复查。",
    "备用钥匙放在玄关蓝色盒子里。",
    "开学后每天六点半起床。",
    "毕业旅行计划去云南。",
    "装修预算是八千元。",
    "服务器的监听端口为8787。",
    "缓存命中率目标是百分之七十。",
    "饼干是猫的名字。",
    "备份脚本名叫 casa-sync。",
    "编辑器使用海盐蓝主题。",
    "看牙的账单已经报销。",
    "旅行箱放在衣柜。",
]

CASES = [
    ("头像", 0),
    ("口腔门诊", 4),
    ("备用钥匙", 5),
    ("casa-sync", 12),
    ("8787", 9),
    ("缓存命中率", 10),
    ("头像名字", 0),
    ("头像方案", 0),
    ("之前的头像", 0),
    ("我家的猫叫什么名字", 11),
    ("明天交哪科练习", 1),
    ("毕业旅行目的地", 7),
    ("个人资料照片", 0),
    ("复诊安排在哪天", 4),
    ("早晨几点钟爬起来", 6),
    ("家装能花多少钱", 8),
    ("放行李的地方", 15),
    ("进门那把备用的钥匙在哪", 5),
    ("晚饭吃啥", None),
    ("明天要穿什么衣服", None),
    ("旅行预算", None),
    ("路由器端口", None),
    ("狗的名字", None),
    ("咖啡豆产地", None),
]


def test_local_semantic_retrieval(tmp_path, monkeypatch):
    directory = get_settings().data_dir / "models/bge-small-zh-v1.5"
    if not (directory / "model.onnx").is_file():
        pytest.skip("optional local encoder not installed")
    pytest.importorskip("onnxruntime")
    pytest.importorskip("tokenizers")
    encoder = Encoder(directory)
    monkeypatch.setattr(
        recall,
        "semantic_match",
        lambda q, rows: encoder.match(q, rows) if rows else None,
    )
    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "personality.json"))
    monkeypatch.setenv("CASPER_HISTORY_CHARS", "80")
    monkeypatch.setenv("CASPER_CONTEXT_PLUGINS", "summary")
    initialize()
    chat = create_conversation()["id"]
    ids = {}
    for i, doc in enumerate(DOCS):
        ids[append_user_message(chat, doc)["id"]] = i
        append_user_message(chat, "填充" * 80)
    cursor = append_user_message(chat, "测试问题")["id"]
    history = recent_history(chat)[:-1]
    missed = []
    for question, expected in CASES:
        current = {"id": cursor, "role": "user", "content": question}
        ctx = prepare_context(
            chat, question, history + [current], [], [], get_settings()
        )
        ctx.lookup(question)
        hits = [
            ids.get(mid, -1)
            for p in ctx.stats["parts"]
            if p["label"] == "主动补查"
            for mid in p["sources"]
        ]
        if hits:
            assert hits[0] == expected, question
        elif expected is not None:
            missed.append(question)
    assert len(missed) <= 3, missed


def test_bigram_limit_applies_after_visibility(tmp_path, monkeypatch):
    from app.db import database

    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_PERSONALITY_PATH", str(tmp_path / "persona.json"))
    initialize()
    chat, visible, hidden = [create_conversation()["id"] for _ in range(3)]
    target = append_user_message(visible, "松树开花")["id"]
    with database() as db:
        db.execute("UPDATE conversations SET cross_recall=0 WHERE id=?", (hidden,))
    for _ in range(70):
        append_user_message(hidden, "松树秘密")
    assert [x["id"] for x in recall.search_history("松树", chat)] == [target]


def test_reviewed_candidate_after_cache_boundary(monkeypatch, tmp_path):
    from app.services import semantic

    monkeypatch.setenv("CASPER_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CASPER_SEMANTIC", "1")
    model = tmp_path / "models/bge-small-zh-v1.5/model.onnx"
    model.parent.mkdir(parents=True)
    model.touch()
    class Fake:
        def match(self, query, rows):
            return rows[-1]
    monkeypatch.setattr(semantic, "_encoder", lambda path: Fake())
    assert semantic.semantic_match("query", list(range(150))) == 149
