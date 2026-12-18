"""Shared switches for trusted plugins. Context providers never receive action access."""
import logging
import os
from importlib import import_module

from .. import HAS_QQ
from ..db import database
from ..services.context_budget import ContextParts

CONTEXT_PLUGINS = {"summary": ".summary", "time": ".temporal", "life": ".life"}


ACTION_PLUGINS = {"memory": ".memory_tools", "images": ".image", "bots": ".bot_message", "voice": ".voice"}
if HAS_QQ:
    ACTION_PLUGINS.update(space=".space_post", account=".qq_actions", snow=".snow")


def allowed_plugins(*, tools=False):
    registry = ACTION_PLUGINS if tools else CONTEXT_PLUGINS
    key = "CASPER_ACTION_PLUGINS" if tools else "CASPER_CONTEXT_PLUGINS"
    configured = os.getenv(key, ",".join(registry))
    return registry.keys() & {name.strip() for name in configured.split(",")}


def enabled_plugins(db=None, *, tools=False):
    if db is None:
        with database() as connection:
            return enabled_plugins(connection, tools=tools)
    disabled = db.execute("SELECT value FROM runtime_preferences WHERE key GLOB 'plugin.off.*'")
    return allowed_plugins(tools=tools) - {row[0] for row in disabled}


def set_enabled(name, enabled):
    if name not in allowed_plugins(tools=name in ACTION_PLUGINS):
        raise ValueError("插件不存在或已由本机配置停用")
    key = "plugin.off." + name
    with database() as db:
        if enabled:
            db.execute("DELETE FROM runtime_preferences WHERE key=?", (key,))
        else:
            db.execute("INSERT OR REPLACE INTO runtime_preferences VALUES (?, ?)", (key, name))
            if name == "life":
                db.execute("DELETE FROM runtime_preferences WHERE key='proactive_chat'")


def add_context_parts(parts: ContextParts, chat, before, query, displaced, current):
    enabled = enabled_plugins()
    states = {}
    for name, module in CONTEXT_PLUGINS.items():
        budget = parts.available
        if name not in enabled or budget <= 0:
            states[name] = "disabled" if name not in enabled else "no_budget"
            continue
        try:
            provide = import_module(module, __name__).provide
            part = provide(chat, before, query, budget, displaced=displaced, current=current)
            if not part:
                states[name] = "empty"
            elif parts.add(part):
                parts.reports[-1]["plugin"] = name
                states[name] = "included"
            else:
                states[name] = "no_budget"
        except Exception as exc:
            logging.getLogger(__name__).exception("Context plugin failed: %s", name)
            parts.reports.append({"label": name, "error": type(exc).__name__})
            states[name] = "error"
    return states
