"""
Memory Action v8 — SQLite persistent memory (OpenClaw-style 24/7)

Replaces memory.json with full SQLite backend.
Supports: memory_set, memory_get, memory_forget, memory_recall, memory_stats
Auto-extracts facts from conversation via auto_extract_and_store().
"""

from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)


def get_memory_context(query: str = "") -> str:
    """
    Returns persistent memory string for LLM system prompt injection.
    Now does semantic keyword search against the full SQLite DB.
    """
    try:
        from core.memory_db import build_context_for_prompt
        return build_context_for_prompt(query)
    except Exception as e:
        log.warning(f"Memory context unavailable: {e}")
        return ""


class MemoryAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        from core import memory_db as db

        if action == "memory_set":
            return self._set(params.get("key", ""), params.get("value", ""),
                             params.get("topic", "general"))
        elif action == "memory_get":
            return self._get(params.get("key", ""))
        elif action == "memory_forget":
            return self._forget(params.get("key", ""))
        elif action == "memory_recall":
            return self._recall(params.get("query", ""))
        elif action == "memory_stats":
            return self._stats()
        return ""

    def _set(self, key: str, value: str, topic: str = "general") -> str:
        if not key or not value:
            return "I need both a key and value to remember something."
        from core import memory_db as db

        if key == "name":
            topic = "identity"
        elif any(x in key for x in ("prefer", "like", "favourite", "favorite")):
            topic = "preference"

        db.store(key, value, topic=topic, source="user")
        return f"Got it — I'll remember {key} is {value}."

    def _get(self, key: str) -> str:
        from core import memory_db as db
        value = db.get(key)
        if value:
            return f"I have {key} stored as: {value}."
        hits = db.recall(key, limit=3)
        if hits:
            return "Closest match: " + hits[0]["value"]
        return f"I don't have anything stored for '{key}'."

    def _forget(self, key: str) -> str:
        from core import memory_db as db
        ok = db.forget(key)
        return f"Forgot '{key}'." if ok else f"Nothing stored for '{key}'."

    def _recall(self, query: str) -> str:
        from core import memory_db as db
        hits = db.recall(query, limit=5)
        if not hits:
            return "Nothing relevant in memory."
        lines = [f"{h['key']}: {h['value']}" for h in hits]
        return "Here's what I remember: " + "; ".join(lines[:3]) + "."

    def _stats(self) -> str:
        from core import memory_db as db
        s = db.stats()
        return (f"Memory has {s['total_entries']} entries, "
                f"oldest from {s.get('oldest_entry', 'unknown')}.")
