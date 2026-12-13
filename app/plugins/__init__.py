"""Ordered, trusted local context plugins. No provider or write API is passed in."""
import logging
import os
from importlib import import_module

from ..services.context_budget import estimate_tokens

CONTEXT_PLUGINS = {"summary": ".summary"}


def context_parts(chat, before, query, budget, stats):
    parts = []
    enabled = {key.strip() for key in os.getenv("CASPER_CONTEXT_PLUGINS", "summary").split(",")}
    for name, module in CONTEXT_PLUGINS.items():
        if name not in enabled or budget <= 0:
            continue
        try:
            provide = import_module(module, __name__).provide
            text, sources = provide(chat, before, query, budget)
            cost = estimate_tokens(text)
            if cost > budget:
                raise ValueError("context budget exceeded")
            stats[f"{name}_sources"] = sources
            stats[f"{name}_count"] = len(sources)
            stats[f"{name}_tokens"] = cost
            parts.append(text)
            budget -= cost
        except Exception as exc:
            logging.getLogger(__name__).exception("Context plugin failed: %s", name)
            stats.setdefault("plugin_errors", {})[name] = type(exc).__name__
    return "".join(parts)
