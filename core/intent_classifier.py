"""
Friday v8 — Pre-LLM Intent Classifier
=======================================
Classifies every user message BEFORE it reaches the LLM.
Zero latency — pure regex + keyword matching, no API call.

Three modes (from the behavioral control doc):
  COMMAND      → user wants something done (open, run, play, search, set)
  QUERY        → user wants information (what, who, when, where, how, why)
  CONVERSATION → user is chatting, joking, or being casual

Why this matters:
  - COMMAND   → short confirmation, skip long LLM reasoning
  - QUERY     → concise factual answer
  - CONVERSATION → natural 1-2 sentence reply
  - Simple commands hit fast-path entirely (no LLM call at all)

Also classifies URGENCY and COMPLEXITY for response shaping.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from utils.logger import get_logger

log = get_logger(__name__)

Mode = Literal["COMMAND", "QUERY", "CONVERSATION"]


# ─────────────────────────────────────────────────────────────────────────────
# Pattern tables
# ─────────────────────────────────────────────────────────────────────────────

# COMMAND patterns — user wants an action performed
_COMMAND_PATTERNS = [
    # App control
    r"^(open|launch|start|run|close|kill|quit|exit)\s+\w+",
    r"^(switch to|go to|bring up|pull up)\s+\w+",
    # Media
    r"^(play|pause|stop|skip|next|previous|mute|unmute)\b",
    r"^(turn (up|down)|volume|louder|quieter|silent)\b",
    r"^(play .+ on (spotify|youtube))",
    # File ops
    r"^(save|open|read|write|delete|move|copy|rename)\s+(the\s+)?(file|doc|folder|directory)",
    r"^(take a screenshot|screenshot)\b",
    # Web
    r"^(search (for)?|google|look up|find)\s+.+",
    r"^(go to|open|navigate to)\s+(https?://|www\.)\S+",
    # System
    r"^(set (a )?timer|set (a )?reminder|remind me)\b",
    r"^(check|show me|what('s| is)) (my )?(battery|cpu|ram|memory|disk)\b",
    r"^(restart|reboot|shutdown|sleep|lock)\b",
    r"^(send (an )?email|email .+ about)\b",
    # Clipboard
    r"^(copy|paste|clear|read).*(clipboard)\b",
    # Memory
    r"^(remember|forget|store|save).+(that|my|the)\b",
    r"^(my name is|i am|i'm from|i work at|i prefer)\b",
    # Skills / cron
    r"^(create a skill|add a job|remind me every)\b",
]

# QUERY patterns — user wants information
_QUERY_PATTERNS = [
    r"^(what|what's|whats)\s+(is|are|was|were|the|my)\b",
    r"^(who|who's|whos)\s+(is|are|was)\b",
    r"^(when|when's|whens)\s+(is|are|was)\b",
    r"^(where|where's|wheres)\s+(is|are|can)\b",
    r"^(why|how|how's|hows)\s+\w+",
    r"^(tell me|explain|describe|summarise|summarize)\s+\w+",
    r"^(what do you (know|remember|think) about)\b",
    r"^(can you tell|do you know|do you remember)\b",
    r"^(is there|are there|does)\s+\w+",
    r"^(what('s| is) the (weather|news|time|date|price|score))\b",
    r"^(how (much|many|long|far|fast|often))\b",
    r"^(give me (a|the|some))\b",
]

# CONVERSATION patterns — casual chat
_CONVERSATION_PATTERNS = [
    r"^(hey|hi|hello|yo|sup|what's up|howdy)\b",
    r"^(thanks|thank you|cheers|appreciate)\b",
    r"^(how are you|how's it going|you okay|you good)\b",
    r"^(that('s| was)|(this is)) (great|awesome|cool|amazing|nice|good|bad|terrible)\b",
    r"^(ha|haha|lol|lmao|heh)\b",
    r"^(okay|ok|alright|sure|got it|sounds good)\b",
    r"^(i (was|am|feel|think|believe|love|hate|like|want))\b",
    r"^(you('re| are) (good|great|amazing|smart|helpful|wrong|right|funny))\b",
    r"^(tell me (a joke|something|about yourself))\b",
    r"^(do you (like|enjoy|prefer|think|believe))\b",
    r"^(what('s| is) your (name|opinion|thought|favorite|favourite))\b",
    r"^(never mind|forget it|cancel that|stop)\b",
]

# Fast-path patterns — bypass LLM entirely (handled by rule router)
_FAST_PATH_PATTERNS = [
    r"^(open|launch|start)\s+(chrome|firefox|edge|brave|safari|vscode|notepad|excel|word|spotify|discord|slack|zoom|teams|whatsapp|telegram)\s*$",
    r"^(play|pause|stop|next|skip|previous)\s*$",
    r"^(mute|unmute)\s*$",
    r"^(volume (up|down))\s*$",
    r"^(what time is it|what's the time|current time)\s*$",
    r"^(take a screenshot|screenshot)\s*$",
    r"^(what('s| is) (my )?(battery|cpu|ram))\s*$",
]

# CORRECTION patterns — user is fixing or cancelling a previous action
_CORRECTION_PATTERNS = [
    r"^(no,?\s*not|no\s+not)\b",
    r"^(wait,?\s*not|actually)\b",
    r"^(no i meant|i meant)\b",
    r"^(change that( to)?|make it)\b",
    r"^(cancel that|undo that|forget that|scratch that)\b",
    r"^(not that( one)?|wrong one)\b",
]


# ─────────────────────────────────────────────────────────────────────────────
# Result dataclass
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class ClassificationResult:
    mode:          Mode             # COMMAND | QUERY | CONVERSATION
    confidence:    float            # 0.0 – 1.0
    is_fast_path:  bool             # True = bypass LLM, use rule router
    is_complex:    bool             # True = needs longer LLM reasoning
    is_correction: bool             # True = user is correcting a prior action
    topics:        list[str]        # detected topic tags e.g. ["media", "system"]
    raw_text:      str              # original input

    def max_response_sentences(self) -> int:
        """How many sentences the agent should aim for."""
        if self.mode == "COMMAND":
            return 1
        if self.is_complex:
            return 3
        return 2

    def response_style_hint(self) -> str:
        """Hint injected into the agent's system prompt for this turn."""
        if self.is_correction:
            return "CORRECTION MODE: user is fixing your last action. Acknowledge briefly and do the corrected version."
        if self.mode == "COMMAND":
            return "COMMAND MODE: 3-8 word confirmation only. No explanation."
        elif self.mode == "QUERY" and self.is_complex:
            return "QUERY MODE: concise answer, max 3 sentences."
        elif self.mode == "QUERY":
            return "QUERY MODE: 1-2 sentence factual answer."
        else:
            return "CONVERSATION MODE: natural, warm, 1-2 sentences."

    @property
    def intent_type(self) -> str:
        if self.is_fast_path:
            return "simple_command"
        if self.mode == "COMMAND" and self.is_complex:
            return "complex_task"
        if self.mode == "COMMAND":
            return "simple_command"
        if self.mode == "QUERY" and self.is_complex:
            return "complex_task"
        return "conversation"


# ─────────────────────────────────────────────────────────────────────────────
# Classifier
# ─────────────────────────────────────────────────────────────────────────────

class IntentClassifier:
    """
    Classifies user text into COMMAND / QUERY / CONVERSATION
    before any LLM call is made.

    Design:
      - Runs in < 1ms (pure Python, no I/O)
      - Falls back to QUERY if uncertain
      - Detects fast-path (no LLM needed at all)
      - Detects complexity for response length shaping
    """

    # Topic keyword map
    _TOPICS = {
        "media":   ["play", "pause", "spotify", "youtube", "music", "song", "track", "volume", "mute"],
        "system":  ["battery", "cpu", "ram", "disk", "memory", "process", "restart", "shutdown"],
        "web":     ["search", "google", "browser", "chrome", "firefox", "website", "url", "news"],
        "files":   ["file", "folder", "document", "save", "open", "read", "write", "delete"],
        "time":    ["timer", "reminder", "alarm", "schedule", "remind", "every", "daily"],
        "memory":  ["remember", "forget", "store", "recall", "what do you know"],
        "skills":  ["skill", "create a skill", "new skill", "add ability"],
        "chat":    ["how are you", "thanks", "joke", "tell me", "you are", "i feel"],
        "weather": ["weather", "forecast", "rain", "temperature", "hot", "cold"],
        "email":   ["email", "send", "inbox", "message", "reply"],
    }

    # Complexity signals — longer LLM response needed
    _COMPLEX_SIGNALS = [
        r"explain (in detail|thoroughly|completely|how|why)",
        r"(summarise|summarize|describe).+(article|page|document|report|email)",
        r"write (a|an|the) (email|script|story|report|essay|code|function|plan)",
        r"(compare|difference between|pros and cons|versus|vs\.?)\b",
        r"(analyse|analyze|review|evaluate|assess)\b",
        r"(step by step|step-by-step|walk me through)\b",
    ]

    def __init__(self):
        self._cmd_rx  = [re.compile(p, re.IGNORECASE) for p in _COMMAND_PATTERNS]
        self._qry_rx  = [re.compile(p, re.IGNORECASE) for p in _QUERY_PATTERNS]
        self._con_rx  = [re.compile(p, re.IGNORECASE) for p in _CONVERSATION_PATTERNS]
        self._fast_rx = [re.compile(p, re.IGNORECASE) for p in _FAST_PATH_PATTERNS]
        self._cplx_rx = [re.compile(p, re.IGNORECASE) for p in self._COMPLEX_SIGNALS]
        self._corr_rx = [re.compile(p, re.IGNORECASE) for p in _CORRECTION_PATTERNS]

    def classify(self, text: str) -> ClassificationResult:
        t = text.strip()
        if not t:
            return ClassificationResult("CONVERSATION", 0.5, False, False, False, [], t)

        # Fast path check (before mode detection)
        is_fast = any(rx.search(t) for rx in self._fast_rx)

        # Correction detection
        is_correction = any(rx.search(t) for rx in self._corr_rx)

        # Mode detection
        mode, confidence = self._detect_mode(t)

        # Topic detection
        topics = self._detect_topics(t)

        # Complexity detection
        is_complex = any(rx.search(t) for rx in self._cplx_rx)
        # Long messages are inherently complex
        if len(t.split()) > 20:
            is_complex = True

        result = ClassificationResult(
            mode          = mode,
            confidence    = confidence,
            is_fast_path  = is_fast,
            is_complex    = is_complex,
            is_correction = is_correction,
            topics        = topics,
            raw_text      = t,
        )

        log.debug(f"[Classifier] '{t[:50]}' → {mode} ({confidence:.0%}) fast={is_fast} complex={is_complex}")
        return result

    def _detect_mode(self, text: str) -> tuple[Mode, float]:
        cmd_score  = sum(1 for rx in self._cmd_rx  if rx.search(text))
        qry_score  = sum(1 for rx in self._qry_rx  if rx.search(text))
        con_score  = sum(1 for rx in self._con_rx  if rx.search(text))

        total = max(cmd_score + qry_score + con_score, 1)

        if cmd_score > qry_score and cmd_score > con_score:
            return "COMMAND", cmd_score / total
        elif con_score > qry_score and con_score > cmd_score:
            return "CONVERSATION", con_score / total
        elif qry_score > 0:
            return "QUERY", qry_score / total

        # Heuristics for ambiguous cases
        t_lower = text.lower()
        if t_lower.endswith("?"):
            return "QUERY", 0.6
        first_word = t_lower.split()[0] if t_lower.split() else ""
        if first_word in ("open", "close", "play", "pause", "run", "start",
                          "stop", "search", "find", "set", "send", "show",
                          "get", "check", "take", "make", "create", "delete",
                          "save", "read", "write", "copy", "move", "kill"):
            return "COMMAND", 0.7
        if first_word in ("what", "who", "when", "where", "why", "how",
                          "can", "could", "would", "is", "are", "do", "does"):
            return "QUERY", 0.65

        return "CONVERSATION", 0.5

    def _detect_topics(self, text: str) -> list[str]:
        t_lower = text.lower()
        found   = []
        for topic, keywords in self._TOPICS.items():
            if any(kw in t_lower for kw in keywords):
                found.append(topic)
        return found


# ─────────────────────────────────────────────────────────────────────────────
# Singleton
# ─────────────────────────────────────────────────────────────────────────────

_classifier: IntentClassifier | None = None

def get_classifier() -> IntentClassifier:
    global _classifier
    if _classifier is None:
        _classifier = IntentClassifier()
    return _classifier


def classify(text: str) -> ClassificationResult:
    """Convenience function — classify a single message."""
    return get_classifier().classify(text)
