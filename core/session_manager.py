"""
Friday v8 — Session Manager (Layer 6: Fully Wired)
====================================================
Always-on conversational loop — now powered by ConversationalEngine.

What changed from the original:
  - _handle_turn() now delegates to ConversationalEngine.process_turn()
    instead of calling InputRouter directly with a static ack
  - Context tracking delegated to ContextTracker (Layer 3)
    instead of a raw deque
  - Idle timeout clears ContextTracker (not just a deque)
  - _clear_context() notifies ConversationalEngine and ContextTracker
  - ConversationalEngine is built lazily on first use (graceful fallback)

What did NOT change:
  - run_forever() loop structure (no wake words, always listening)
  - _capture_turn() audio pipeline
  - _speak() TTS wrapper
  - _ui_post() UI state events
  - start_session / stop_session lifecycle
  - Exit phrase detection
  - Noise phrase filtering

This file is the top of the stack:
  SessionManager
    └── ConversationalEngine (Layer 1)
          ├── AcknowledgementEngine
          ├── EngagementLayer    (Layer 2)
          ├── ContextTracker     (Layer 3)
          ├── ResponseFormatter  (Layer 4)
          └── ProactivityEngine  (Layer 5)
"""

from __future__ import annotations

import threading
import time
from collections import deque

from utils.logger import get_logger

log = get_logger(__name__)

_EXIT_PHRASES = {
    "stop",
    "exit",
    "that's all",
    "thats all",
    "goodbye",
    "cancel conversation",
    "reset conversation",
    "clear context",
}

_NOISE_PHRASES = {
    "hey friday",
    "friday",
    "hey",
    "hi friday",
    "hello friday",
    "okay friday",
    "ok friday",
    "hey jarvis",
    "hey drivers",
}


def _get_session_cfg() -> dict:
    try:
        from utils.config import cfg
        return cfg.get("session", {})
    except Exception:
        return {}


class SessionManager:
    """
    Always-on conversational loop.
    When wake words are disabled the engine enters this loop directly on startup.

    Now powered by ConversationalEngine — all 5 sub-layers active.
    Context is managed by ContextTracker with intelligent goal + topic tracking.
    """

    def __init__(self, stt, input_router, output_router, tts, ui=None):
        self._stt           = stt
        self._input_router  = input_router
        self._output_router = output_router
        self._tts           = tts
        self._ui            = ui

        scfg = _get_session_cfg()
        self._idle_timeout    = float(scfg.get("idle_timeout", 18))
        self._max_turns       = int(scfg.get("context_turns", 5))
        self._greeting        = scfg.get("greeting", "Systems online.")
        self._state_lock      = threading.Lock()
        self._session_active  = False
        self._last_activity   = 0.0

        # Legacy context deque kept for fallback compatibility
        self._context: deque[dict] = deque(maxlen=self._max_turns * 2)

        # ConversationalEngine — built lazily on first turn
        self._conv_engine = None
        self._engine_lock = threading.Lock()

        log.info("SessionManager initialised (ConversationalEngine mode)")

    # ── ConversationalEngine (lazy init) ─────────────────────────────────────

    def _get_engine(self):
        with self._engine_lock:
            if self._conv_engine is None:
                try:
                    from core.conversational_engine import build_conversational_engine
                    self._conv_engine = build_conversational_engine(
                        input_router  = self._input_router,
                        output_router = self._output_router,
                        tts           = self._tts,
                    )
                    log.info("ConversationalEngine built and active")
                except Exception as e:
                    log.error(f"ConversationalEngine build failed: {e} — using fallback")
                    self._conv_engine = None
        return self._conv_engine

    # ── Session lifecycle ─────────────────────────────────────────────────────

    @property
    def session_active(self) -> bool:
        with self._state_lock:
            return self._session_active

    def start_session(self, announce: bool = True):
        with self._state_lock:
            self._session_active = True
        self._last_activity = time.time()
        self._ui_post("state", "wake")
        if announce:
            self._speak(self._greeting, wait=True)

    def stop_session(self, reason: str = "Session stopped."):
        self._tts.stop()
        self._clear_context()
        with self._state_lock:
            self._session_active = False
        log.info(reason)
        self._ui_post("state", "idle")

    # ── Main loop ────────────────────────────────────────────────────────────

    def run_forever(self, stop_event=None):
        if not self.session_active:
            self.start_session(announce=False)

        while not (stop_event and stop_event.is_set()):
            self._ui_post("state", "listening")
            transcript = self._capture_turn()

            if not transcript:
                if self.session_active and self._timed_out():
                    self._speak("Still here.", wait=False)
                    self._clear_context()
                    self._last_activity = time.time()
                continue

            if not self.session_active:
                self.start_session(announce=False)

            self._last_activity = time.time()

            if self._should_exit(transcript):
                self._output_router.deliver_interruptible("Context cleared.")
                self.stop_session("User cleared the active conversation.")
                self.start_session(announce=False)
                continue

            self._ui_post("transcript", transcript)
            response = self._handle_turn(transcript)
            self._ui_post("response", response)
            self._ui_post("state", "speaking")
            self._output_router.deliver_interruptible(response)
            self._ui_post("state", "listening")

    # ── Turn handling ────────────────────────────────────────────────────────

    def _handle_turn(self, transcript: str) -> str:
        engine = self._get_engine()
        if engine is not None:
            try:
                result = engine.process_turn(
                    transcript=transcript,
                    source="voice",
                )
                return result.text or "Done."
            except Exception as e:
                log.error(f"[SM] ConversationalEngine error: {e} — falling back")
        return self._fallback_handle_turn(transcript)

    def _fallback_handle_turn(self, transcript: str) -> str:
        try:
            from core.intent_classifier import classify
            classification = classify(transcript)
            context = self._context_messages()

            if classification.intent_type != "simple_command":
                self._speak("On it.", wait=False)

            try:
                response = self._input_router.route_text(
                    transcript,
                    source="voice",
                    context=context,
                )
            finally:
                if classification.intent_type != "simple_command":
                    self._tts.stop()

            self._remember("user", transcript)
            self._remember("assistant", response or "Done.")
            return response or "Done."
        except Exception as e:
            log.error(f"[SM] Fallback handle_turn error: {e}")
            return "Something went wrong."

    # ── Audio capture ────────────────────────────────────────────────────────

    def _capture_turn(self) -> str:
        """
        Record one turn of audio from the mic and transcribe it.
        
        Returns the transcript string, or "" on silence/noise.
        Surfaces real errors to the log — never silently swallows them.
        """
        try:
            from utils.audio import record_audio_until_silence
        except ImportError:
            log.error(
                "_capture_turn: utils.audio could not be imported. "
                "Is pyaudio installed? Run: pip install pyaudio"
            )
            return ""

        try:
            # Stop TTS before recording — mic must be free
            self._tts.stop()

            audio = record_audio_until_silence()
            if audio is None:
                # Silence or noise — not an error
                return ""

            transcript = (self._stt.transcribe(audio) or "").strip()

            if not transcript:
                return ""

            lower = transcript.lower().rstrip(".,!?")
            if lower in _NOISE_PHRASES:
                log.debug(f"Noise phrase filtered: '{transcript}'")
                return ""

            return transcript

        except OSError as e:
            # Mic device error — most likely another stream has it
            log.error(
                f"_capture_turn: Mic device error: {e}. "
                "Another audio stream may be holding the mic. "
                "Check InterruptHandler or WakeWordEngine stream state."
            )
            return ""
        except Exception as e:
            log.error(f"_capture_turn: Unexpected error: {e}", exc_info=True)
            return ""

    # ── Context management ───────────────────────────────────────────────────

    def _remember(self, role: str, content: str):
        self._context.append({"role": role, "content": content})

    def _context_messages(self) -> list[dict]:
        max_messages = max(2, self._max_turns * 2)
        return list(self._context)[-max_messages:]

    def _clear_context(self):
        self._context.clear()
        engine = self._conv_engine
        if engine and hasattr(engine, "_context_tracker") and engine._context_tracker:
            try:
                engine._context_tracker.reset(reason="session_stop")
            except Exception:
                pass
        if engine and hasattr(engine, "_proactivity") and engine._proactivity:
            try:
                engine._proactivity.reset()
            except Exception:
                pass

    # ── Timing ───────────────────────────────────────────────────────────────

    def _timed_out(self) -> bool:
        return (time.time() - self._last_activity) >= self._idle_timeout

    @staticmethod
    def _should_exit(transcript: str) -> bool:
        return transcript.strip().lower().rstrip(".,!?") in _EXIT_PHRASES

    # ── Speech ───────────────────────────────────────────────────────────────

    def _speak(self, text: str, wait: bool):
        if not text:
            return
        self._tts.stop()
        self._tts.speak_async(text)
        if wait and hasattr(self._tts, "wait_until_done"):
            self._tts.wait_until_done(timeout=4.0)
        elif wait:
            time.sleep(0.75)

    # ── UI events ────────────────────────────────────────────────────────────

    def _ui_post(self, event: str, data: str = ""):
        if self._ui is None:
            return
        try:
            self._ui.post(event, data)
        except Exception:
            pass

    # ── Inspection ───────────────────────────────────────────────────────────

    @property
    def engine_active(self) -> bool:
        return self._conv_engine is not None

    def get_engine_summary(self) -> str:
        engine = self._conv_engine
        if not engine:
            return "ConversationalEngine: not built"
        ct = getattr(engine, "_context_tracker", None)
        if ct:
            return ct.summary()
        return f"ConversationalEngine: {engine.turn_count} turns | mode={engine.last_mode}"
