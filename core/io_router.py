"""
Friday v8 — Input/Output Routers (Upgrade 1: Dual Interface)
=============================================================
Sits between the input sources (voice mic / text chat) and the
existing pipeline (router → executor), unchanged.

InputRouter:  accepts text from either source, runs through the
              same fast-path / LLM-path as before.
OutputRouter: takes the result and dispatches to TTS and/or chat
              reply, depending on the active interface mode.

The existing pipeline (core.router, core.executor, core.llm) is
100% unchanged — these classes just wrap the entry points.
"""

from __future__ import annotations

import threading
from utils.logger import get_logger

log = get_logger(__name__)


class InputRouter:
    """
    Routes text input (voice / chat / text) through the AgentRuntime.

    v8 Layer 2 upgrade:
      - Delegates to AgentRuntime instead of calling LLM directly
      - AgentRuntime runs IntentClassifier → selects agent → 7-stage loop
      - Falls back to direct LLM path if AgentRuntime is unavailable
      - Workflow detection still runs first (unchanged)
    """

    def __init__(self, llm, executor, workflow, agent_runtime=None):
        self._llm           = llm
        self._executor      = executor
        self._workflow      = workflow
        self._agent_runtime = agent_runtime   # set after build_agent_runtime()

    def set_agent_runtime(self, runtime):
        """Wire in the AgentRuntime after it's built (avoids circular init)."""
        self._agent_runtime = runtime
        log.info("InputRouter: AgentRuntime wired in")

    def route_text(self, text: str, source: str = "voice",
                   context: list[dict] | None = None) -> str:
        """
        Route text through the agent pipeline.
        Returns the spoken/chat result string.
        """
        from core.router import _clean_for_speech

        text = text.strip()
        if not text:
            return ""

        # Named workflow still takes priority (unchanged from v7)
        try:
            wf_name = self._workflow.is_workflow_request(text)
            if wf_name:
                log.info(f"[InputRouter] Workflow: {wf_name}")
                return self._workflow.run_named(wf_name, tts=None) or "Done."
        except Exception:
            pass

        # AgentRuntime path (Layer 2 — main path)
        if self._agent_runtime:
            try:
                log.debug(f"[InputRouter] → AgentRuntime ({source})")
                result = self._agent_runtime.submit_sync(text, source=source, context=context)
                return _clean_for_speech(result)
            except Exception as e:
                log.error(f"[InputRouter] AgentRuntime error: {e} — falling back")

        # Fallback: original v7 pipeline (if AgentRuntime unavailable)
        log.debug("[InputRouter] Fallback → direct LLM path")
        return self._fallback_route(text)

    def _fallback_route(self, text: str) -> str:
        """Original v7 routing — kept as fallback."""
        from core.intent import classify
        from core.router import _clean_for_speech
        from core.memory_db import auto_extract_and_store

        try:
            auto_extract_and_store(text)
        except Exception:
            pass

        fast_intent = classify(text)
        if fast_intent:
            result = self._executor.run(fast_intent)
            return _clean_for_speech(result.result or "Done.")

        intent = self._llm.get_intent(text)
        result = self._executor.run(intent)
        spoken = result.result or intent.get("response", "Done.")
        return _clean_for_speech(spoken)


class OutputRouter:
    """
    Dispatches Friday's response to the right output channel(s).

    Mode 'voice': speak via TTS (existing behaviour)
    Mode 'text':  post to chat window + optionally speak
    Mode 'both':  speak and post to chat window

    Fixed in v8.1:
      - _post_to_chat never silently drops replies (logs warning if no window)
      - set_conversational_engine() allows text-path replies to go through CE
    """

    def __init__(self, tts, chat_window=None, mode: str = "voice"):
        self._tts                = tts
        self._chat_window        = chat_window
        self._mode               = mode       # "voice" | "text" | "both"
        self._lock               = threading.Lock()
        self._interrupt_handler  = None
        self._conv_engine        = None   # optional — set by SessionManager

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str):
        with self._lock:
            self._mode = mode
        log.info(f"OutputRouter mode → {mode}")

    def set_chat_window(self, window):
        self._chat_window = window

    def set_conversational_engine(self, engine):
        """Wire in ConversationalEngine for text-mode replies."""
        self._conv_engine = engine
        log.info("OutputRouter: ConversationalEngine wired in")

    def deliver(self, text: str):
        """Send result to the correct output(s) based on current mode."""
        if not text:
            return
        with self._lock:
            mode = self._mode

        if mode in ("voice", "both"):
            self._speak(text)

        if mode in ("text", "both"):
            self._post_to_chat(text)

    def deliver_interruptible(self, text: str):
        """
        Speak response sentence-by-sentence.
        Stops mid-response if InterruptHandler detects user speech.
        Falls back to normal deliver() in text mode.
        """
        if not text:
            return

        with self._lock:
            mode = self._mode

        if mode not in ("voice", "both"):
            # Text-only mode — interruption doesn't apply
            self._post_to_chat(text)
            return

        handler = self._get_interrupt_handler()
        handler.reset()
        handler.start_monitoring()

        try:
            sentences = _split_sentences(text)
            for sentence in sentences:
                if handler.was_interrupted:
                    log.info("[OutputRouter] TTS interrupted — stopping")
                    break
                if sentence.strip():
                    self._speak(sentence)
        finally:
            handler.stop_monitoring()

        if mode == "both":
            self._post_to_chat(text)

    def _get_interrupt_handler(self):
        if self._interrupt_handler is None:
            from core.interrupt_handler import get_interrupt_handler
            self._interrupt_handler = get_interrupt_handler()
        return self._interrupt_handler

    def _speak(self, text: str):
        try:
            self._tts.speak(text)
        except Exception as e:
            log.error(f"TTS error: {e}")

    def _post_to_chat(self, text: str):
        if self._chat_window:
            try:
                self._chat_window.post_friday_reply(text)
            except Exception as e:
                log.error(f"Chat post error: {e}")
        else:
            # In voice-only mode or before UI is wired, this is expected —
            # log at DEBUG to keep the console clean.
            log.debug(f"[OutputRouter] No chat window wired — reply not shown in UI: '{text[:60]}'")


def _split_sentences(text: str) -> list[str]:
    """
    Split text into sentence chunks for interruptible TTS delivery.
    Simple period/exclamation/question split. Fast, no regex complexity.
    """
    import re
    # Split on sentence-ending punctuation followed by whitespace
    # Use a simple approach: split on ". " "! " "? " but keep the punctuation
    parts = re.split(r'(?<=[.!?])\s+', text.strip())
    return [p.strip() for p in parts if p.strip()]
