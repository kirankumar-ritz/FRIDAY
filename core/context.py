from __future__ import annotations

from typing import List
"""
Conversation Context — sliding window + optional session persistence.
Saves last N turns to disk so Nova remembers the previous conversation.
"""

import json
from collections import deque
from pathlib import Path
from utils.config import cfg
from utils.logger import get_logger

log = get_logger(__name__)

HISTORY_FILE = Path(__file__).parent.parent / "history.json"
MAX_SAVED    = 6   # turns to persist across sessions


class ConversationContext:
    def __init__(self):
        max_turns = cfg["llm"].get("context_turns", 8)
        self._history: deque = deque(maxlen=max_turns * 2)
        self._load_history()
        log.debug(f"Context window: {max_turns} turns, loaded {len(self._history)} messages from disk")

    def add_user(self, text: str):
        self._history.append({"role": "user", "content": text})
        self._save_history()

    def add_assistant(self, text: str):
        self._history.append({"role": "assistant", "content": text})
        self._save_history()

    def get_history(self) -> List[dict]:
        return list(self._history)

    def clear(self):
        self._history.clear()
        if HISTORY_FILE.exists():
            HISTORY_FILE.unlink()
        log.debug("Conversation context cleared.")

    def _save_history(self):
        try:
            messages = list(self._history)
            # Only save last MAX_SAVED turns
            to_save  = messages[-(MAX_SAVED * 2):]
            HISTORY_FILE.write_text(
                json.dumps(to_save, ensure_ascii=False),
                encoding="utf-8"
            )
        except Exception as e:
            log.debug(f"Could not save history: {e}")

    def _load_history(self):
        try:
            if HISTORY_FILE.exists():
                data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
                for msg in data:
                    self._history.append(msg)
        except Exception as e:
            log.debug(f"Could not load history: {e}")

    def __len__(self):
        return len(self._history)
