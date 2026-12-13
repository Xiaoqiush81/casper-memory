"""Ordered, trusted local context plugins. No provider or write API is passed in."""
import logging
import os
from importlib import import_module

from ..services.context_budget import ContextParts

CONTEXT_PLUGINS = {"summary": ".summary"}


def add_context_parts(parts: ContextParts, chat, before, query, displaced):
    enabled = {key.strip() for key in os.getenv("CASPER_CONTEXT_PLUGINS", "summary").split(",")}
    for name, module in CONTEXT_PLUGINS.items():
        budget = parts.available
        if name not in enabled or budget <= 0:
            continue
        try:
            provide = import_module(module, __name__).provide
            part = provide(chat, before, query, budget, displaced=displaced)
            if part and not parts.add(part):
                raise ValueError("context budget exceeded")
        except Exception as exc:
            logging.getLogger(__name__).exception("Context plugin failed: %s", name)
            parts.reports.append({"label": name, "error": type(exc).__name__})
