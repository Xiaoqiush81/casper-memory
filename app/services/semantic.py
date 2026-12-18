"""Optional offline local semantic encoder with separated memory & snippet caches."""
import logging
import os
from functools import lru_cache
from pathlib import Path
from threading import Lock

from ..config import get_settings

_lock = Lock()
_MIN_SCORE = 0.50
_MIN_MARGIN = 0.025
_MAX_DOCUMENTS = 512


class Encoder:
    def __init__(self, directory: Path):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=256)
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            str(directory / "model.onnx"), options, providers=["CPUExecutionProvider"]
        )

        self._memory_doc = lru_cache(maxsize=1024)(self._encode_titled)
        self._snippet_doc = lru_cache(maxsize=128)(self.encode)

    def encode(self, text):
        tokens = self.tokenizer.encode(text)
        inputs = {"input_ids": tokens.ids, "attention_mask": tokens.attention_mask,
                  "token_type_ids": tokens.type_ids}
        feeds = {i.name: self.np.array([inputs[i.name]], dtype=self.np.int64)
                 for i in self.session.get_inputs()}
        vector = self.session.run(None, feeds)[0][0, 0]
        return vector / self.np.linalg.norm(vector)

    def _encode_titled(self, title, content):
        return (self.encode(title) + self.encode(title + "。" + content)) / 2

    def document(self, title, content):
        return self._memory_doc(title, content) if title else self._snippet_doc(content)

    def rank(self, query, rows, *, limit=10, min_score=0.45):
        vector = self.encode(query[:1000])
        scored = sorted(((float(self.document(r.get("title", ""), r["content"]) @ vector), r) for r in rows), key=lambda p: p[0], reverse=True)
        return [dict(r, semantic_score=round(s, 3)) for s, r in scored[:limit] if s >= min_score]

    def match(self, query, rows):
        vector = self.encode(query[:1000])
        scores = [float(self.document(row.get("title", ""), row["content"]) @ vector) for row in rows]
        best = max(range(len(rows)), key=scores.__getitem__)
        score = scores.pop(best)
        # Untitled excerpts use full cosine instead of the title/body average.
        minimum = _MIN_SCORE if rows[best].get("title") else 0.63
        if not rows[best].get("title") and len(scores) and score - max(scores) >= 0.12:
            minimum = 0.55
        if score >= minimum and score - max(scores, default=0) >= _MIN_MARGIN:
            return dict(rows[best], semantic_score=round(score, 3))


@lru_cache(maxsize=1)
def _encoder(directory):
    return Encoder(directory)


def _run_encoder(fn, rows, default):
    if not rows or os.getenv("CASPER_SEMANTIC", "1") == "0":
        return default
    directory = get_settings().data_dir / "models" / "bge-small-zh-v1.5"
    if not (directory / "model.onnx").is_file():
        return default
    with _lock:
        try:
            return fn(_encoder(directory), rows[:_MAX_DOCUMENTS])
        except Exception:
            logging.getLogger(__name__).warning("Local encoder unavailable; using lexical recall", exc_info=True)
            return default


def semantic_match(query, rows):
    return _run_encoder(lambda enc, pool: enc.match(query, pool), rows, None)


def semantic_rank(query, rows, *, limit=10, min_score=0.46):
    return [] if limit <= 0 else _run_encoder(lambda enc, pool: enc.rank(query, pool, limit=limit, min_score=min_score), rows, [])
