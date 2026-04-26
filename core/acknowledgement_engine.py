"""
Friday v8 — Acknowledgement Engine
=====================================
Fires an instant spoken acknowledgement BEFORE the LLM call starts.
Fills the 0.8–2s dead-air gap where Friday would otherwise be silent.

The LLM call begins in parallel — ack is spoken while it runs.

Design:
  - Zero LLM calls (pure pattern matching — <1ms)
  - Reuses IntentClassifier mode already being computed
  - Never repeats same ack twice in a row
  - No ack for casual conversation (just respond naturally)
  - Pool rotates to feel human, not looped
"""

from __future__ import annotations

import random
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Ack pools — keep these short, natural, non-robotic
# ─────────────────────────────────────────────────────────────────────────────

_COMMAND_ACKS = [
    "On it.",
    "Got it.",
    "Yep.",
    "Right.",
    "One sec.",
]

_QUERY_ACKS = [
    "One sec.",
    "Checking.",
    "Let me pull that up.",
    "Give me a moment.",
]

_COMPLEX_ACKS = [
    "Give me a sec.",
    "On it — this'll take a moment.",
    "One sec, pulling that together.",
]

# Correction acks — when user fixes a previous command
_CORRECTION_ACKS = [
    "Got it, changing that.",
    "Fixing that.",
    "Right, correcting it.",
]

# Exit/farewell — no ack, session closes
_NO_ACK_MODES = {"CONVERSATION"}


# ─────────────────────────────────────────────────────────────────────────────
# AcknowledgementEngine
# ─────────────────────────────────────────────────────────────────────────────

class AcknowledgementEngine:
    """
    Picks an instant spoken acknowledgement for a user turn.

    Usage:
        ack = engine.pick(transcript, classification)
        if ack:
            output_router.deliver(ack)   # speak immediately
        # LLM already running in parallel thread
    """

    def __init__(self):
        self._last_ack: str | None = None   # avoid repeating same ack twice

    def pick(self, transcript: str, classification=None) -> str | None:
        """
        Returns a short ack string, or None if no ack is appropriate.

        classification: ClassificationResult from IntentClassifier (optional —
                        falls back to fast local detection if not provided).
        """
        mode       = self._get_mode(transcript, classification)
        is_complex = getattr(classification, "is_complex",  False)
        is_correction = self._is_correction(transcript)

        # Corrections get their own pool
        if is_correction:
            return self._pick_from(_CORRECTION_ACKS)

        # Conversation → no ack, just respond
        if mode in _NO_ACK_MODES:
            return None

        # Pick pool by mode + complexity
        if is_complex:
            pool = _COMPLEX_ACKS
        elif mode == "COMMAND":
            pool = _COMMAND_ACKS
        else:
            pool = _QUERY_ACKS

        return self._pick_from(pool)

    # ── helpers ──────────────────────────────────────────────────────────────

    def _pick_from(self, pool: list[str]) -> str:
        choices = [a for a in pool if a != self._last_ack]
        if not choices:
            choices = pool  # all exhausted — allow repeat
        chosen = random.choice(choices)
        self._last_ack = chosen
        log.debug(f"[AckEngine] → '{chosen}'")
        return chosen

    def _get_mode(self, transcript: str, classification) -> str:
        if classification is not None:
            return getattr(classification, "mode", "QUERY")
        # Fast local fallback (no classifier passed)
        t = transcript.strip().lower()
        first = t.split()[0] if t.split() else ""
        if first in ("open", "close", "play", "pause", "stop", "run", "start",
                     "set", "send", "search", "find", "take", "volume",
                     "mute", "unmute", "remind", "create", "delete"):
            return "COMMAND"
        if t.endswith("?") or first in ("what", "who", "when", "where", "why", "how"):
            return "QUERY"
        return "CONVERSATION"

    @staticmethod
    def _is_correction(transcript: str) -> bool:
        """Detect if the user is correcting a previous command."""
        t = transcript.strip().lower()
        correction_starters = (
            "no,", "no not", "wait,", "wait not", "actually",
            "no i meant", "i meant", "change that", "make it",
            "cancel that", "undo that", "forget that", "scratch that",
            "not that", "wrong one",
        )
        return any(t.startswith(s) for s in correction_starters)


# ─────────────────────────────────────────────────────────────────────────────
# Singleton
# ─────────────────────────────────────────────────────────────────────────────

_engine: AcknowledgementEngine | None = None

def get_ack_engine() -> AcknowledgementEngine:
    global _engine
    if _engine is None:
        _engine = AcknowledgementEngine()
    return _engine
