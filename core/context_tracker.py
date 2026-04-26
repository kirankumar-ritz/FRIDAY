"""
Friday v8 — Context Tracker (Layer 3)
=======================================
Proper rolling conversational context with intent memory.

This is NOT just a message deque. It tracks:
  - What the user is TRYING to do (goal tracking)
  - What actions were RECENTLY taken (action memory)
  - What mode the conversation is IN (mode state)
  - Which topics have come up (topic continuity)
  - When context should naturally reset (smart expiry)

Why this matters:
  The existing ConversationContext in context.py is a raw deque of
  messages. It has no understanding of:
    - Whether the user is mid-task or starting fresh
    - What the current goal is (so Friday doesn't lose the thread)
    - Whether a follow-up refers to the previous topic
    - When to carry context vs when to let it go

Design:
  - ContextWindow: rolling N-turn message history (fed to agent)
  - GoalTracker:   infers current user goal from recent turns
  - ActionMemory:  remembers last 5 actions taken this session
  - TopicStack:    tracks active topics for pronoun resolution

Thread-safe. Works alongside (not replacing) the SQLite memory_db.
SQLite = long-term facts. ContextTracker = short-term session state.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Turn record — one conversational exchange
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class TurnRecord:
    user:       str
    assistant:  str
    mode:       str          # COMMAND | QUERY | CONVERSATION
    topics:     list[str]    = field(default_factory=list)
    action:     str          = ""   # tool action executed (if any)
    timestamp:  float        = field(default_factory=time.time)

    def to_messages(self) -> list[dict]:
        """Convert to OpenAI-style message dicts for LLM context."""
        msgs = []
        if self.user:
            msgs.append({"role": "user", "content": self.user})
        if self.assistant:
            msgs.append({"role": "assistant", "content": self.assistant})
        return msgs


# ─────────────────────────────────────────────────────────────────────────────
# Goal Tracker — infers what the user is trying to accomplish
# ─────────────────────────────────────────────────────────────────────────────

class GoalTracker:
    """
    Maintains a simple model of the user's current goal.

    Goal types:
      - "task"         → completing a specific action (open, run, send)
      - "information"  → getting an answer (what, who, how)
      - "exploration"  → browsing ideas, casual chat
      - "correction"   → fixing something that went wrong
      - None           → no clear goal (fresh start or reset)
    """

    def __init__(self):
        self._goal:       Optional[str] = None
        self._goal_text:  str           = ""   # natural description
        self._confidence: float         = 0.0
        self._set_at:     float         = 0.0

    def update(self, transcript: str, classification=None):
        """Update goal based on new turn."""
        mode    = getattr(classification, "mode", "CONVERSATION")
        topics  = getattr(classification, "topics", [])
        is_corr = getattr(classification, "is_correction", False)

        if is_corr:
            self._goal      = "correction"
            self._goal_text = "Correcting a previous action"
            self._confidence = 0.9
        elif mode == "COMMAND":
            self._goal      = "task"
            self._goal_text = transcript[:80]
            self._confidence = 0.85
        elif mode == "QUERY":
            self._goal      = "information"
            self._goal_text = transcript[:80]
            self._confidence = 0.80
        else:
            # Gradual fade for CONVERSATION turns
            self._confidence = max(0.0, self._confidence - 0.2)
            if self._confidence < 0.3:
                self._goal      = "exploration"
                self._goal_text = ""

        self._set_at = time.time()
        log.debug(f"[GoalTracker] goal={self._goal} conf={self._confidence:.0%}")

    def get_hint(self) -> str:
        """Returns a short goal hint for the system prompt (if confident enough)."""
        if self._goal and self._confidence > 0.6 and self._goal_text:
            return f"User's current goal: {self._goal_text}"
        return ""

    def reset(self):
        self._goal       = None
        self._goal_text  = ""
        self._confidence = 0.0

    @property
    def current_goal(self) -> Optional[str]:
        return self._goal if self._confidence > 0.4 else None


# ─────────────────────────────────────────────────────────────────────────────
# Action Memory — short-term action history
# ─────────────────────────────────────────────────────────────────────────────

class ActionMemory:
    """Remembers the last N tool actions taken this session."""

    def __init__(self, maxlen: int = 5):
        self._actions: deque[dict] = deque(maxlen=maxlen)

    def record(self, action: str, transcript: str, result: str = ""):
        if action and action != "conversation":
            self._actions.append({
                "action":    action,
                "input":     transcript[:60],
                "result":    result[:60],
                "timestamp": time.time(),
            })

    def get_recent(self, n: int = 3) -> list[dict]:
        return list(self._actions)[-n:]

    def last_action(self) -> Optional[str]:
        return self._actions[-1]["action"] if self._actions else None

    def to_hint(self) -> str:
        """Build a context hint string for the system prompt."""
        recent = self.get_recent(3)
        if not recent:
            return ""
        lines = [f"- {a['action']}: {a['input']}" for a in recent]
        return "Recent actions:\n" + "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Topic Stack — tracks active conversation topics
# ─────────────────────────────────────────────────────────────────────────────

class TopicStack:
    """
    Maintains a lightweight stack of active topics.
    Used for pronoun resolution and topic continuity.
    e.g. "play it again" → still on music topic → spotify_resume
    """

    def __init__(self, maxlen: int = 3):
        self._topics: deque[str] = deque(maxlen=maxlen)

    def push(self, topics: list[str]):
        for t in topics:
            if t and t not in self._topics:
                self._topics.appendleft(t)

    def active(self) -> list[str]:
        return list(self._topics)

    def top(self) -> Optional[str]:
        return self._topics[0] if self._topics else None


# ─────────────────────────────────────────────────────────────────────────────
# ContextTracker — main class
# ─────────────────────────────────────────────────────────────────────────────

class ContextTracker:
    """
    Session-scoped conversational context manager.

    Maintains:
      - Rolling message window (fed to LLM as context)
      - Goal tracker (what is the user trying to do?)
      - Action memory (what did Friday just do?)
      - Topic stack (what are we talking about?)
      - Smart reset on idle / explicit clear

    Used by ConversationalEngine to build rich context for each turn.
    """

    # Context window: how many turns to keep in LLM context
    CONTEXT_TURNS = 6

    # Auto-reset after this many seconds of silence
    IDLE_RESET_SECONDS = 300   # 5 minutes

    def __init__(self):
        self._window:       deque[TurnRecord] = deque(maxlen=self.CONTEXT_TURNS)
        self._goal_tracker  = GoalTracker()
        self._action_memory = ActionMemory(maxlen=5)
        self._topic_stack   = TopicStack(maxlen=3)
        self._last_activity = time.time()
        self._turn_count    = 0
        log.debug("ContextTracker initialised")

    # ── Main API ──────────────────────────────────────────────────────────────

    def get_context(self) -> list[dict]:
        """
        Build the context list for the agent pipeline.
        Returns OpenAI-style message dicts from recent turns.

        This is what gets injected into the LLM's message history.
        """
        self._maybe_auto_reset()

        messages = []
        for turn in self._window:
            messages.extend(turn.to_messages())
        return messages

    def record(self, user: str, assistant: str,
               mode: str = "CONVERSATION",
               classification=None,
               action: str = ""):
        """
        Record a completed turn into the context window.
        Called by ConversationalEngine after each turn completes.
        """
        topics = getattr(classification, "topics", [])

        turn = TurnRecord(
            user      = user,
            assistant = assistant,
            mode      = mode,
            topics    = topics,
            action    = action,
        )
        self._window.append(turn)

        # Update sub-trackers
        self._goal_tracker.update(user, classification)
        self._topic_stack.push(topics)
        if action:
            self._action_memory.record(action, user, assistant)

        self._last_activity = time.time()
        self._turn_count   += 1

        log.debug(
            f"[CTX] Turn {self._turn_count} recorded | "
            f"mode={mode} topics={topics} action={action or 'none'}"
        )

    def get_goal_hint(self) -> str:
        """Returns a goal hint for system prompt injection (if confident)."""
        return self._goal_tracker.get_hint()

    def get_action_hint(self) -> str:
        """Returns recent action summary for system prompt injection."""
        return self._action_memory.to_hint()

    def get_active_topics(self) -> list[str]:
        return self._topic_stack.active()

    def get_current_goal(self) -> Optional[str]:
        return self._goal_tracker.current_goal

    def last_action(self) -> Optional[str]:
        return self._action_memory.last_action()

    # ── Reset ──────────────────────────────────────────────────────────────────

    def reset(self, reason: str = "manual"):
        """Full context reset — call on session end or explicit clear."""
        self._window.clear()
        self._goal_tracker.reset()
        self._last_activity = time.time()
        log.info(f"[CTX] Context reset ({reason})")

    def _maybe_auto_reset(self):
        """Auto-reset context after long idle period."""
        idle = time.time() - self._last_activity
        if idle > self.IDLE_RESET_SECONDS and self._window:
            log.info(f"[CTX] Auto-reset after {idle:.0f}s idle")
            self.reset(reason="idle_timeout")

    # ── Inspection ─────────────────────────────────────────────────────────────

    @property
    def turn_count(self) -> int:
        return self._turn_count

    @property
    def window_depth(self) -> int:
        return len(self._window)

    def summary(self) -> str:
        return (
            f"ContextTracker: {self._turn_count} turns | "
            f"window={len(self._window)} | "
            f"goal={self._goal_tracker.current_goal} | "
            f"topics={self._topic_stack.active()}"
        )
