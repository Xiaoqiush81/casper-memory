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
_MEMORY_CACHE_SIZE = 1024
_SNIPPET_CACHE_SIZE = 128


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

        # Keep reviewed long-term memories in a dedicated cache so ephemeral chat snippets
        # from `related_recent` / `search_history` never evict cached memory vectors.
        self._memory_doc = lru_cache(maxsize=_MEMORY_CACHE_SIZE)(self._encode_titled)
        self._snippet_doc = lru_cache(maxsize=_SNIPPET_CACHE_SIZE)(self.encode)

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
        if not title:
            return self._snippet_doc(content)
        return self._memory_doc(title, content)

    def rank(self, query, rows, *, limit=10, min_score=0.45):
        vector = self.encode(query[:1000])
        scored = []
        for row in rows:
            score = float(self.document(row.get("title", ""), row["content"]) @ vector)
            if score >= min_score:
                scored.append((score, row))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [dict(row, semantic_score=round(score, 3)) for score, row in scored[:limit]]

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


def _load_encoder():
    if os.getenv("CASPER_SEMANTIC", "1") == "0":
        return None
    directory = get_settings().data_dir / "models" / "bge-small-zh-v1.5"
    if not (directory / "model.onnx").is_file():
        return None
    return _encoder(directory)


def semantic_match(query, rows):
    if not rows:
        return None
    with _lock:
        try:
            enc = _load_encoder()
            return enc.match(query, rows[:_MAX_DOCUMENTS]) if enc else None
        except Exception:
            logging.getLogger(__name__).warning("Local encoder unavailable; using lexical recall", exc_info=True)
            return None


def semantic_rank(query, rows, *, limit=10, min_score=0.46):
    if not rows or limit <= 0:
        return []
    with _lock:
        try:
            enc = _load_encoder()
            return enc.rank(query, rows[:_MAX_DOCUMENTS], limit=limit, min_score=min_score) if enc else []
        except Exception:
            logging.getLogger(__name__).warning("Local encoder unavailable; using lexical recall", exc_info=True)
            return []
