"""
Friday v8 — Conversational Engine (Layer 1)
============================================
The brain behind every response. Replaces the raw _handle_turn() logic
in SessionManager with a structured, intelligent conversational model.

Design philosophy:
  - Think fast, respond faster
  - Every response is intentional — no filler, no padding
  - Context is always alive — no isolated input
  - Action always beats explanation
  - Three-part response structure: Acknowledge → Core → Insight (optional)

This is NOT a wrapper around LLM calls.
This IS the decision layer that shapes HOW Friday speaks.

Architecture:
  ConversationalEngine
    ├── receives raw transcript + classification
    ├── decides response mode (COMMAND / QUERY / CONVERSATION)
    ├── selects the right acknowledgement (or none)
    ├── routes to agent pipeline
    ├── shapes the final output via ResponseFormatter
    └── returns a EngineResponse (text + metadata)

Called by: SessionManager._handle_turn()
Calls into: InputRouter → AgentRuntime → MainAgent (7-stage loop)
"""

from __future__ import annotations

import time
import threading
from dataclasses import dataclass, field
from typing import Optional
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Engine Response — what the engine returns per turn
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class EngineResponse:
    """
    Structured result from one conversational turn.
    Everything the output layer needs to speak, display, and log.
    """
    text:           str               # final spoken/displayed text
    mode:           str = "CONVERSATION"  # COMMAND | QUERY | CONVERSATION
    acknowledged:   bool = False      # did we fire a micro-ack?
    action_taken:   str = ""          # action name if tool was executed
    latency_ms:     float = 0.0
    had_error:      bool = False

    def __str__(self) -> str:
        return self.text


# ─────────────────────────────────────────────────────────────────────────────
# ConversationalEngine
# ─────────────────────────────────────────────────────────────────────────────

class ConversationalEngine:
    """
    Core conversational brain for Friday.

    Replaces the flat _handle_turn() method in SessionManager with a
    structured, context-aware, personality-consistent pipeline.

    Instantiated once — lives for the lifetime of the process.
    Thread-safe via internal lock.
    """

    def __init__(self, input_router, output_router, tts,
                 ack_engine=None, engagement_layer=None,
                 context_tracker=None, response_formatter=None,
                 proactivity_engine=None):

        self._input_router       = input_router
        self._output_router      = output_router
        self._tts                = tts
        self._ack_engine         = ack_engine
        self._engagement         = engagement_layer
        self._context_tracker    = context_tracker
        self._response_formatter = response_formatter
        self._proactivity        = proactivity_engine
        self._lock               = threading.Lock()

        # Live state
        self._last_mode:      str   = "CONVERSATION"
        self._turn_count:     int   = 0
        self._last_action:    str   = ""
        self._ack_started_at: float = 0.0

        log.info("ConversationalEngine ready")

    # ── Main entry point ──────────────────────────────────────────────────────

    def process_turn(self, transcript: str,
                     classification=None,
                     source: str = "voice") -> EngineResponse:
        """
        Process one user turn end-to-end.

        Flow:
          1. Classify (reuse pre-computed if available)
          2. Fire micro-ack immediately (async, before LLM)
          3. Route through agent pipeline
          4. Shape response via formatter + engagement
          5. Inject proactive suggestion if confident
          6. Return EngineResponse

        This is the single point of entry for all conversational turns.
        """
        t_start = time.perf_counter()

        transcript = transcript.strip()
        if not transcript:
            return EngineResponse(text="", mode="CONVERSATION")

        # Step 1: Classify if not pre-computed
        if classification is None:
            try:
                from core.intent_classifier import classify
                classification = classify(transcript)
            except Exception:
                classification = None

        mode = getattr(classification, "mode", "CONVERSATION")
        is_complex = getattr(classification, "is_complex", False)
        is_fast    = getattr(classification, "is_fast_path", False)

        log.debug(f"[CE] Turn {self._turn_count + 1} | mode={mode} fast={is_fast} complex={is_complex}")

        # Step 2: Fire micro-ack immediately (non-blocking, parallel with LLM)
        ack_fired = False
        if self._ack_engine and not is_fast:
            ack_text = self._ack_engine.pick(transcript, classification)
            if ack_text:
                self._fire_ack_async(ack_text)
                ack_fired = True

        # Step 3: Build context for agent
        context = []
        if self._context_tracker:
            context = self._context_tracker.get_context()

        # Step 4: Route through agent pipeline
        raw_response = ""
        action_taken = ""
        had_error    = False

        try:
            raw_response = self._input_router.route_text(
                transcript,
                source=source,
                context=context,
            )
        except Exception as e:
            log.error(f"[CE] Pipeline error: {e}")
            raw_response = self._engine_fallback(mode)
            had_error = True
        finally:
            # Graceful ack teardown:
            # Use _ack_started_at set by _fire_ack_async (not local time)
            # so we know whether the ack actually started speaking.
            if ack_fired:
                started = self._ack_started_at
                if started and started > 0:
                    elapsed_ms = (time.perf_counter() - started) * 1000
                    if elapsed_ms < 400:
                        time.sleep(max(0, (400 - elapsed_ms) / 1000))
                try:
                    self._tts.stop(wait=False)
                except Exception:
                    pass

        raw_response = raw_response or "Done."

        # Step 5: Shape response via ResponseFormatter
        shaped = raw_response
        if self._response_formatter:
            try:
                shaped = self._response_formatter.format(
                    text=raw_response,
                    mode=mode,
                    is_complex=is_complex,
                    classification=classification,
                )
            except Exception as e:
                log.debug(f"[CE] Formatter skipped: {e}")
                shaped = raw_response

        # Step 6: Apply engagement layer (tone modulation, connectors)
        engaged = shaped
        if self._engagement:
            try:
                engaged = self._engagement.apply(
                    text=shaped,
                    mode=mode,
                    turn_count=self._turn_count,
                    last_mode=self._last_mode,
                    classification=classification,
                )
            except Exception as e:
                log.debug(f"[CE] Engagement skipped: {e}")
                engaged = shaped

        # Step 7: Proactive suggestion injection (optional, high-confidence only)
        final = engaged
        if self._proactivity and not had_error:
            try:
                suggestion = self._proactivity.suggest(
                    transcript=transcript,
                    response=engaged,
                    classification=classification,
                    context=context,
                )
                if suggestion:
                    # Append suggestion as a natural continuation
                    final = engaged.rstrip(".!?") + ". " + suggestion
            except Exception as e:
                log.debug(f"[CE] Proactivity skipped: {e}")

        # Step 8: Update state
        latency_ms = (time.perf_counter() - t_start) * 1000
        with self._lock:
            self._last_mode  = mode
            self._turn_count += 1
            if action_taken:
                self._last_action = action_taken

        # Step 9: Update context tracker
        if self._context_tracker:
            try:
                self._context_tracker.record(
                    user=transcript,
                    assistant=final,
                    mode=mode,
                    classification=classification,
                )
            except Exception:
                pass

        log.debug(f"[CE] Done in {latency_ms:.0f}ms → '{final[:60]}'")

        return EngineResponse(
            text         = final,
            mode         = mode,
            acknowledged = ack_fired,
            action_taken = action_taken,
            latency_ms   = latency_ms,
            had_error    = had_error,
        )

    # ── Ack firing (non-blocking) ─────────────────────────────────────────────

    def _fire_ack_async(self, ack_text: str):
        """
        Speak the micro-ack in a background thread.
        Returns immediately — LLM call runs in parallel.
        Tracks start time so teardown knows whether speech has begun.
        """
        self._ack_started_at = None

        def _speak():
            try:
                self._tts.stop(wait=False)
                # Small gap so stop() fully clears before speak_async
                import time; time.sleep(0.05)
                self._ack_started_at = time.perf_counter()
                self._tts.speak_async(ack_text)
            except Exception as e:
                log.debug(f"[CE] Ack speak failed: {e}")

        t = threading.Thread(target=_speak, daemon=True, name="CE_ack")
        t.start()

    # ── Fallback response ─────────────────────────────────────────────────────

    @staticmethod
    def _engine_fallback(mode: str) -> str:
        """Safe fallback when the pipeline fails. Mode-aware."""
        if mode == "COMMAND":
            return "Couldn't do that. Try again."
        if mode == "QUERY":
            return "Not sure. Can you rephrase?"
        return "Something went wrong."

    # ── State inspection (for debugging / dashboard) ──────────────────────────

    @property
    def turn_count(self) -> int:
        with self._lock:
            return self._turn_count

    @property
    def last_mode(self) -> str:
        with self._lock:
            return self._last_mode


# ─────────────────────────────────────────────────────────────────────────────
# Factory
# ─────────────────────────────────────────────────────────────────────────────

def build_conversational_engine(input_router, output_router, tts) -> ConversationalEngine:
    """
    Build a ConversationalEngine with all available sub-layers.
    Sub-layers are loaded lazily — missing ones are skipped gracefully.

    Called from main.py / launcher after InputRouter and OutputRouter exist.
    """
    ack_engine         = None
    engagement_layer   = None
    context_tracker    = None
    response_formatter = None
    proactivity_engine = None

    # AcknowledgementEngine (already exists in v8)
    try:
        from core.acknowledgement_engine import get_ack_engine
        ack_engine = get_ack_engine()
        log.info("[CE] AcknowledgementEngine loaded")
    except Exception as e:
        log.warning(f"[CE] AcknowledgementEngine unavailable: {e}")

    # EngagementLayer (Layer 2 — built next)
    try:
        from core.engagement_layer import EngagementLayer
        engagement_layer = EngagementLayer()
        log.info("[CE] EngagementLayer loaded")
    except Exception as e:
        log.debug(f"[CE] EngagementLayer not yet available: {e}")

    # ContextTracker (Layer 3 — built next)
    try:
        from core.context_tracker import ContextTracker
        context_tracker = ContextTracker()
        log.info("[CE] ContextTracker loaded")
    except Exception as e:
        log.debug(f"[CE] ContextTracker not yet available: {e}")

    # ResponseFormatter (Layer 4 — built next)
    try:
        from core.response_formatter import ResponseFormatter
        response_formatter = ResponseFormatter()
        log.info("[CE] ResponseFormatter loaded")
    except Exception as e:
        log.debug(f"[CE] ResponseFormatter not yet available: {e}")

    # ProactivityEngine (Layer 5 — built next)
    try:
        from core.proactivity_engine import ProactivityEngine
        proactivity_engine = ProactivityEngine()
        log.info("[CE] ProactivityEngine loaded")
    except Exception as e:
        log.debug(f"[CE] ProactivityEngine not yet available: {e}")

    return ConversationalEngine(
        input_router       = input_router,
        output_router      = output_router,
        tts                = tts,
        ack_engine         = ack_engine,
        engagement_layer   = engagement_layer,
        context_tracker    = context_tracker,
        response_formatter = response_formatter,
        proactivity_engine = proactivity_engine,
    )
