"""Optional offline fallback for the small, reviewed memory collection."""
import logging
import os
from functools import lru_cache
from pathlib import Path
from threading import Lock

from ..config import get_settings

_lock = Lock()
_MIN_SCORE = 0.50
_MIN_MARGIN = 0.025
_EXCERPT_CACHE = 128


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

        # Keep the bounded reviewed pool warm even when browsing transient history.
        self.document = lru_cache(maxsize=544)(self._document)
        self.excerpt = lru_cache(maxsize=_EXCERPT_CACHE)(self.encode)

    def encode(self, text):
        tokens = self.tokenizer.encode(text)
        inputs = {"input_ids": tokens.ids, "attention_mask": tokens.attention_mask,
                  "token_type_ids": tokens.type_ids}
        feeds = {i.name: self.np.array([inputs[i.name]], dtype=self.np.int64)
                 for i in self.session.get_inputs()}
        vector = self.session.run(None, feeds)[0][0, 0]
        return vector / self.np.linalg.norm(vector)

    def _document(self, title, content):
        return (self.encode(title) + self.encode(title + "。" + content)) / 2

    def match(self, query, rows):
        vector = self.encode(query[:1000])
        scores = []
        for row in rows:
            title, text = row["title"], row["content"]
            embedding = self.document(title, text) if title else self.excerpt(text)
            scores.append(float(embedding @ vector))
        best = max(range(len(rows)), key=scores.__getitem__)
        score = scores.pop(best)
        # Untitled excerpts use full cosine instead of the title/body average.
        minimum = _MIN_SCORE if rows[best]["title"] else 0.63
        if not rows[best]["title"] and len(scores) and score - max(scores) >= 0.12:
            minimum = 0.55
        if score >= minimum and score - max(scores, default=0) >= _MIN_MARGIN:
            return dict(rows[best], semantic_score=round(score, 3))


@lru_cache(maxsize=1)
def _encoder(directory):
    return Encoder(directory)


def semantic_match(query, rows):
    if not rows or os.getenv("CASPER_SEMANTIC", "1") == "0":
        return None
    directory = get_settings().data_dir / "models" / "bge-small-zh-v1.5"
    if not (directory / "model.onnx").is_file():
        return None
    with _lock:
        try:
            return _encoder(directory).match(query, rows)
        except Exception:
            logging.getLogger(__name__).warning("Local encoder unavailable; using lexical recall", exc_info=True)
            return None
