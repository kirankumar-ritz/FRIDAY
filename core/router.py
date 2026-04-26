"""
Command Router v6.0 — registry-backed, fast/smart path aware.

Flow:
  text → IntentClassifier → fast-path? → execute directly
                          → smart-path? → LLM → execute
                          
The router never calls the LLM. That's the LLMEngine's job.
The router only dispatches to the right tool.
"""

import re
from core.tool_registry import ToolRegistry
from utils.logger import get_logger

log = get_logger(__name__)

MAX_SPEAK_CHARS = 280

SELF_SPOKEN = {
    "web_search", "memory_set", "memory_get", "memory_forget",
    "set_timer", "set_reminder", "cancel_timer",
    "screen_read", "screen_ocr",
    "volume", "brightness", "media_control",
    "clipboard_read", "clipboard_write", "clipboard_clear",
}


class CommandRouter:
    def __init__(self):
        self._registry = ToolRegistry()
        log.info(f"Router ready — {len(self._registry.list_actions())} actions via tool registry")
        log.debug(self._registry.summary())

    def dispatch(self, intent: dict) -> str:
        action       = intent.get("action", "conversation")
        params       = intent.get("params", {})
        llm_response = intent.get("response", "").strip()
        fast_path    = intent.get("_fast_path", False)

        tool = self._registry.get_for_action(action)
        if tool is None:
            log.warning(f"No tool for action: '{action}'")
            return llm_response or "I'm not sure how to do that yet."

        try:
            log.debug(f"{'FAST' if fast_path else 'LLM '} → {action} {params}")
            result = tool.execute(action=action, params=params)

            if action == "conversation":
                return llm_response or "Done."

            if action in SELF_SPOKEN and result and result.strip():
                return _clean_for_speech(result)

            if result and result.strip():
                return _clean_for_speech(result)

            return llm_response or "Done."

        except Exception as e:
            log.error(f"Action '{action}' failed: {e}")
            return "Something went wrong with that."

    def get_registry(self) -> ToolRegistry:
        return self._registry


def _clean_for_speech(text: str) -> str:
    text = re.sub(r'[A-Za-z]:[\\//][^\s,;]+', '', text)    # file paths
    text = re.sub(r'https?://\S+', '', text)                 # URLs
    text = re.sub(r'\b\w+\.exe\b', '', text, flags=re.I)    # .exe names
    text = re.sub(r'\b\w+\.dll\b', '', text, flags=re.I)    # .dll names
    text = re.sub(r'\b\w+\.bat\b', '', text, flags=re.I)    # .bat names
    # Strip markdown formatting symbols but NOT underscores in identifiers
    # Underscores between word chars = snake_case, not markdown italic
    text = re.sub(r'\*\*(.+?)\*\*', r'\1', text)            # **bold** → bold
    text = re.sub(r'\*(.+?)\*',     r'\1', text)            # *italic* → italic
    text = re.sub(r'`(.+?)`',       r'\1', text)            # `code` → code
    text = re.sub(r'(?<!\w)_(?!\w)', '', text)              # lone underscores only
    text = re.sub(r'[*#\[\]{}|<>]', '', text)               # other markdown symbols
    text = re.sub(r'\s+', ' ', text).strip()
    if len(text) > MAX_SPEAK_CHARS:
        text = text[:MAX_SPEAK_CHARS].rsplit(' ', 1)[0] + '...'
    return text or "Done."
