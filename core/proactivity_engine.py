"""
Friday v8 — Proactivity Engine (Layer 5)
==========================================
Anticipates the next logical step and offers it — when confidence is high.

Rules (strict):
  - ONLY suggest when confidence > 0.75
  - ONLY one suggestion per response
  - ONLY if it adds real value (not obvious)
  - NEVER ask obvious questions
  - NEVER suggest more than once in a row on the same topic

Design principle:
  "Anticipate next logical step when confidence is high.
   Offer suggestions only if they add real value."

Example:
  User: "Run this script"
  Response: "Running. This may take a minute."
  [NO suggestion — it's already implied]

  User: "Open Chrome"
  Response: "Chrome is open."
  Suggestion: "Want me to search something?" ← only if it fits naturally

  User: "What's the weather?"
  Response: "28°C and sunny in Bengaluru."
  Suggestion: "Want the forecast for the week?" ← genuinely useful

  User: "Send an email to Raj"
  Response: "Email sent."
  [NO suggestion — task is complete, nothing to add]

Suggestions are injected as natural continuations, not separate sentences.
They are short, conversational, and optional — never pushy.

Confidence scoring:
  - High action specificity → high confidence (open chrome, play music)
  - Multi-step tasks → suggest next step
  - Information queries → offer related context
  - Casual chat → no suggestion
"""

from __future__ import annotations

import re
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Suggestion rule tables
# ─────────────────────────────────────────────────────────────────────────────

# Each rule: (trigger_keywords, required_topics, suggestion_text, confidence)
# Trigger keywords: in user transcript (case-insensitive)
# Required topics:  from classification.topics (ANY match = passes)
# Confidence:       0.0–1.0, must exceed CONFIDENCE_THRESHOLD

_CONFIDENCE_THRESHOLD = 0.72

_SUGGESTION_RULES: list[dict] = [
    # Browser opened → offer to search
    {
        "triggers":  ["open chrome", "open firefox", "open edge", "open browser"],
        "topics":    ["web"],
        "action":    "browser_open",
        "suggest":   "Want me to search something?",
        "confidence": 0.80,
    },
    # App opened → offer to do something with it
    {
        "triggers":  ["open spotify"],
        "topics":    ["media"],
        "action":    "open_app",
        "suggest":   "Want me to play something specific?",
        "confidence": 0.82,
    },
    # Weather → offer forecast
    {
        "triggers":  ["weather", "temperature", "how hot", "how cold"],
        "topics":    ["weather"],
        "action":    "weather_current",
        "suggest":   "Want the forecast for the week?",
        "confidence": 0.78,
    },
    # Screenshot → offer to copy to clipboard or share
    {
        "triggers":  ["screenshot", "take a screenshot"],
        "topics":    [],
        "action":    "screenshot",
        "suggest":   "Want me to copy it to clipboard?",
        "confidence": 0.75,
    },
    # Email read → offer to reply
    {
        "triggers":  ["read email", "check email", "emails", "inbox"],
        "topics":    ["email"],
        "action":    "email_read",
        "suggest":   "Want to reply to any of them?",
        "confidence": 0.76,
    },
    # News → offer to open an article
    {
        "triggers":  ["news", "headlines", "latest"],
        "topics":    ["web"],
        "action":    "get_news",
        "suggest":   "Want me to open any of those?",
        "confidence": 0.74,
    },
    # Volume changed → offer to adjust further
    {
        "triggers":  ["volume up", "volume down", "louder", "quieter", "turn it up", "turn it down"],
        "topics":    ["media"],
        "action":    "volume",
        "suggest":   "Want me to set a specific level?",
        "confidence": 0.73,
    },
    # File written → offer to open it
    {
        "triggers":  ["write", "save", "created", "file"],
        "topics":    ["files"],
        "action":    "file_write",
        "suggest":   "Want me to open it?",
        "confidence": 0.76,
    },
    # System status checked → offer to kill a heavy process
    {
        "triggers":  ["cpu", "ram", "memory", "processes", "slow"],
        "topics":    ["system"],
        "action":    "system_status",
        "suggest":   "Want me to kill anything heavy?",
        "confidence": 0.77,
    },
    # Timer set → offer to set a reminder too
    {
        "triggers":  ["set a timer", "timer for"],
        "topics":    ["time"],
        "action":    "set_timer",
        "suggest":   "Want a reminder too when it goes off?",
        "confidence": 0.74,
    },
]


# ─────────────────────────────────────────────────────────────────────────────
# ProactivityEngine
# ─────────────────────────────────────────────────────────────────────────────

class ProactivityEngine:
    """
    Evaluates each turn and optionally injects a single proactive suggestion.

    Stateful:
      - Tracks last suggestion to avoid repetition
      - Tracks suggestion cooldown (don't suggest every single turn)
      - Tracks which topic was last suggested (avoid same topic twice in a row)
    """

    def __init__(self):
        self._last_suggestion:  str | None = None
        self._last_topic:       str | None = None
        self._cooldown:         int        = 0   # turns before next suggestion
        log.debug("ProactivityEngine initialised")

    def suggest(self,
                transcript: str,
                response: str,
                classification=None,
                context: list[dict] | None = None) -> str | None:
        """
        Evaluate the current turn and return a suggestion string, or None.

        Args:
            transcript:     user's text this turn
            response:       Friday's response this turn
            classification: pre-computed ClassificationResult
            context:        recent message history

        Returns:
            A short suggestion string (e.g. "Want me to search something?")
            or None if no suggestion is appropriate.
        """
        # Respect cooldown
        if self._cooldown > 0:
            self._cooldown -= 1
            return None

        # Never suggest in COMMAND mode if task just completed cleanly
        mode = getattr(classification, "mode", "CONVERSATION")
        if mode == "CONVERSATION":
            return None   # casual chat never gets a suggestion

        # Never suggest if response already ends with a question
        if response.strip().endswith("?"):
            return None

        topics  = getattr(classification, "topics", [])
        t_lower = transcript.lower()

        # Evaluate rules
        for rule in _SUGGESTION_RULES:
            # Check confidence threshold
            if rule["confidence"] < _CONFIDENCE_THRESHOLD:
                continue

            # Check topic match (if rule has topic requirements)
            if rule["topics"] and not any(t in topics for t in rule["topics"]):
                continue

            # Check trigger match
            if not any(trigger in t_lower for trigger in rule["triggers"]):
                continue

            suggestion = rule["suggest"]

            # Avoid repeating the same suggestion
            if suggestion == self._last_suggestion:
                continue

            # Avoid same topic as last suggestion
            rule_topics = rule.get("topics", [])
            if rule_topics and rule_topics[0] == self._last_topic:
                continue

            # All checks passed — fire this suggestion
            self._last_suggestion = suggestion
            self._last_topic      = rule_topics[0] if rule_topics else None
            self._cooldown        = 2   # wait 2 turns before suggesting again

            log.debug(f"[Proactivity] Suggesting: '{suggestion}'")
            return suggestion

        return None

    def reset(self):
        """Reset proactivity state (on session clear)."""
        self._last_suggestion = None
        self._last_topic      = None
        self._cooldown        = 0
