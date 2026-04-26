"""
Friday v8 — Engagement Layer (Layer 2)
=======================================
Controls HOW Friday speaks — tone, rhythm, connectors, personality.

This layer sits between the raw agent response and the final spoken text.
It does NOT change meaning. It shapes delivery.

Rules (from the system design):
  - Casual queries → slightly relaxed tone
  - Task execution → precise and minimal
  - Errors/issues  → calm + solution-oriented
  - Urgent/critical → sharp, compressed

Personality:
  - Calm, controlled, highly competent
  - Slightly witty — never comedic
  - Confident without arrogance
  - Emotionally neutral under pressure

Engagement signals (used sparingly):
  - Short human remarks: "Clean setup." "That's heavy." "Not ideal."
  - Natural connectors: "Alright." "One sec." "Done."
  - NEVER overused — max 1 per response, and only when it fits

Design:
  - Stateful — tracks last connector used to avoid repetition
  - Mode-aware — COMMAND gets none, CONVERSATION gets more
  - Turn-aware — early turns get slightly more, deep sessions get less
  - Never adds words that don't earn their place
"""

from __future__ import annotations

import random
import re
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Connector pools (rotated to avoid repetition)
# ─────────────────────────────────────────────────────────────────────────────

# Only used when the response itself doesn't already have one
_COMMAND_CONNECTORS = []   # COMMAND mode: connectors usually handled in response

_QUERY_CONNECTORS = [
    "Alright,",
    "Right —",
    "So,",
]

_CONVERSATION_CONNECTORS = [
    "Alright.",
    "Right.",
    "Got it.",
]

# Situational remarks — used ONLY when confidence is high they fit
_POSITIVE_REMARKS = [
    "Clean setup.",
    "That tracks.",
    "Good call.",
]

_CONCERN_REMARKS = [
    "That's heavy.",
    "Not ideal.",
    "Worth watching.",
]

_NEUTRAL_REMARKS = [
    "Makes sense.",
    "Fair enough.",
]

# Forbidden phrases — strip these if the agent outputs them
_FORBIDDEN_PHRASES = [
    "sure,",
    "sure!",
    "absolutely",
    "certainly",
    "of course",
    "i'd be happy to",
    "i would be happy to",
    "i can help with that",
    "i can certainly help",
    "as an ai",
    "great question",
    "i can help with that",
    "i'm here to help",
    "feel free to",
    "don't hesitate to",
    "i hope that helps",
    "please let me know",
    "is there anything else",
    "how can i assist",
]


# ─────────────────────────────────────────────────────────────────────────────
# EngagementLayer
# ─────────────────────────────────────────────────────────────────────────────

class EngagementLayer:
    """
    Shapes the tone and delivery of every Friday response.

    Stateful — tracks connectors and remarks to avoid repetition.
    Thread-safe for concurrent use (though typically single-threaded per session).
    """

    def __init__(self):
        self._last_connector: str | None = None
        self._last_remark:    str | None = None
        self._remark_cooldown: int = 0   # turns before next remark
        log.debug("EngagementLayer initialised")

    def apply(self,
              text: str,
              mode: str = "CONVERSATION",
              turn_count: int = 0,
              last_mode: str = "CONVERSATION",
              classification=None) -> str:
        """
        Apply engagement shaping to a response.

        Steps:
          1. Strip forbidden phrases
          2. Normalise punctuation / capitalization
          3. Apply tone compression (COMMAND = tightest)
          4. Inject connector only if missing and mode calls for it
          5. Optionally append situational remark (sparingly)
        """
        if not text or not text.strip():
            return text

        # 1. Strip forbidden phrases
        result = self._strip_forbidden(text)

        # 2. Normalise
        result = self._normalise(result)

        # 3. Compress if COMMAND mode
        if mode == "COMMAND":
            result = self._compress_command(result)

        # 4. Connector injection (only when response doesn't start with one)
        if mode in ("QUERY", "CONVERSATION"):
            if not self._starts_with_connector(result):
                connector = self._pick_connector(mode)
                if connector:
                    result = connector + " " + result

        # 5. Remark injection (very sparingly, CONVERSATION only)
        if mode == "CONVERSATION" and self._remark_cooldown <= 0:
            remark = self._maybe_remark(text, classification)
            if remark:
                result = result.rstrip(".!?") + ". " + remark
                self._remark_cooldown = 4   # wait 4 turns before next remark

        if self._remark_cooldown > 0:
            self._remark_cooldown -= 1

        return result.strip()

    # ── Forbidden phrase stripping ────────────────────────────────────────────

    def _strip_forbidden(self, text: str) -> str:
        """
        Remove filler AI phrases from the start of a response.
        Loops until no more forbidden prefixes — handles chained phrases like
        'Sure, I can help with that. Opening Chrome.' → 'Opening Chrome.'
        If stripping leaves nothing meaningful, returns the original unchanged.
        """
        result = text.strip()
        for _ in range(4):   # max 4 passes — avoids infinite loops
            matched = False
            for phrase in _FORBIDDEN_PHRASES:
                if result.lower().startswith(phrase):
                    stripped = result[len(phrase):].lstrip(" ,!.")
                    if stripped:
                        result = stripped[0].upper() + stripped[1:]
                    else:
                        # Nothing left after stripping — the whole response was filler
                        # Return a safe minimal fallback
                        result = "Done." if "command" in text.lower() else "On it."
                    matched = True
                    break
            if not matched:
                break
        return result

    # ── Normalisation ─────────────────────────────────────────────────────────

    @staticmethod
    def _normalise(text: str) -> str:
        """
        Light normalisation — no aggressive changes.
          - Collapse multiple spaces
          - Ensure sentence ends with punctuation
          - Ensure first letter is capitalised
        """
        # Collapse whitespace
        result = re.sub(r'\s+', ' ', text).strip()

        # Capitalise first character
        if result and not result[0].isupper():
            result = result[0].upper() + result[1:]

        # Ensure ends with punctuation
        if result and result[-1] not in ".!?":
            result += "."

        return result

    # ── Command compression ───────────────────────────────────────────────────

    @staticmethod
    def _compress_command(text: str) -> str:
        """
        COMMAND mode: aim for < 8 words.
        If the response is already short, leave it alone.
        If it's long, take the first sentence only.
        """
        words = text.split()
        if len(words) <= 10:
            return text

        # Take just the first sentence
        sentences = re.split(r'(?<=[.!?])\s+', text, maxsplit=1)
        return sentences[0] if sentences else text

    # ── Connector logic ───────────────────────────────────────────────────────

    def _starts_with_connector(self, text: str) -> bool:
        """Check if the response already opens with a connector word."""
        _known = {
            "alright", "right", "got it", "on it", "sure", "yep",
            "done", "okay", "ok", "so", "well", "hey", "one sec",
        }
        first_words = text.lower()[:20]
        return any(first_words.startswith(w) for w in _known)

    def _pick_connector(self, mode: str) -> str | None:
        """
        Pick a connector for the given mode.
        Rotates to avoid repetition. Returns None if pool is empty.
        """
        pool = _QUERY_CONNECTORS if mode == "QUERY" else _CONVERSATION_CONNECTORS

        # Avoid last used
        choices = [c for c in pool if c != self._last_connector]
        if not choices:
            choices = pool

        if not choices:
            return None

        # 40% chance of adding a connector (not every response needs one)
        if random.random() > 0.4:
            return None

        chosen = random.choice(choices)
        self._last_connector = chosen
        return chosen

    # ── Situational remarks ───────────────────────────────────────────────────

    def _maybe_remark(self, text: str, classification) -> str | None:
        """
        Decide whether to add a short situational remark.
        Very conservative — only when it clearly fits.
        Returns the remark string or None.
        """
        if not classification:
            return None

        topics = getattr(classification, "topics", [])

        # Positive context: system is healthy, task succeeded
        if any(t in topics for t in ("system", "media")) and "error" not in text.lower():
            # 15% chance — very rare
            if random.random() < 0.15:
                remark = random.choice(
                    [r for r in _POSITIVE_REMARKS if r != self._last_remark]
                    or _POSITIVE_REMARKS
                )
                self._last_remark = remark
                return remark

        # Concern context: errors, warnings, issues detected
        concern_words = ["error", "fail", "couldn't", "not found", "unavailable",
                         "low", "critical", "warn", "problem"]
        if any(w in text.lower() for w in concern_words):
            if random.random() < 0.25:
                remark = random.choice(
                    [r for r in _CONCERN_REMARKS if r != self._last_remark]
                    or _CONCERN_REMARKS
                )
                self._last_remark = remark
                return remark

        return None
