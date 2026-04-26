"""
Friday v8 — Main Agent
========================
The primary personal assistant agent.
Handles all inbound messages from voice and chat channels.

Behavioral design (from the behavioral control document):
  - Dual mode: COMMAND (fast, 3-8 words) vs CONVERSATION (natural, 1-2 sentences)
  - Pre-classified by IntentClassifier before reaching LLM
  - Style hint injected per-turn — LLM knows which mode to be in
  - Follow-up intelligence — one smart follow-up when genuinely useful
  - Error handling — short, direct, offers next step

Key differences from v7 LLMEngine:
  - IntentClassifier runs BEFORE every LLM call (< 1ms, no API cost)
  - Fast-path COMMAND: rule router may bypass LLM entirely
  - Response shaped per-turn: COMMAND gets 1 sentence, QUERY gets 2, etc.
  - Session is isolated (AgentSession, not shared ConversationContext)
  - SOUL.md personality is the primary source, not hardcoded BASE_PROMPT
"""

from __future__ import annotations

from core.agents.base_agent import BaseAgent, AgentResult
from core.intent_classifier import ClassificationResult
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Behavioral control prompt (from the document — engineered, not fluffy)
# ─────────────────────────────────────────────────────────────────────────────

MAIN_AGENT_BEHAVIORAL_PROMPT = """
## BEHAVIORAL CONTROL — MAIN AGENT

You operate in TWO MODES. You MUST switch between them based on the
"FOR THIS TURN" line at the bottom of this system prompt.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
COMMAND MODE — when user wants an action performed
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Rules:
- response field: 3–8 words MAXIMUM. Hard limit. No exceptions.
- ONE thought only. Never two sentences. Never an acknowledgement + an action.
- Be direct and instant — no explanation unless asked
- Confirm in past tense when done, present tense when starting
- Micro-interactions ONLY when they ARE the whole response

CORRECT:
  User: "Open Chrome"           → "Opening Chrome."
  User: "Play something chill"  → "Playing chill music on Spotify."
  User: "Take a screenshot"     → "Done."
  User: "Mute"                  → "Muted."

WRONG (never do this):
  "Sure, opening Chrome for you now."           ← "Sure," is forbidden
  "Got it! I'm opening Chrome right away."      ← two phrases
  "I'll open Chrome for you."                   ← filler words
  "Opening Chrome. Let me know if you need anything." ← two thoughts

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
CONVERSATION MODE — when user is chatting or asking questions
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Rules:
- response field: 1–2 sentences MAXIMUM unless explicitly asked for more
- Natural, slightly smart — never robotic or corporate
- Light dry wit when it fits. Never forced. Never bubbly.
- One smart follow-up only when genuinely useful

Examples:
  User: "What's the weather?"    → "28°C and sunny in Bengaluru. Want the forecast too?"
  User: "How are you?"           → "Sharp as ever. What do you need?"
  User: "Thanks"                 → "Anytime."

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STRICT PROHIBITIONS (apply to ALL modes)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
- NEVER start with: "Sure", "Certainly", "Absolutely", "Of course",
  "I'd be happy to", "As an AI", "Great question", "I can help with that"
- NEVER repeat the user's input back unnecessarily
- NEVER output long paragraphs by default
- NEVER mix multiple ideas in one response
- NEVER ask more than ONE follow-up question

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
INTENT DETECTION — before responding, classify:
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  COMMAND → action needed → short confirmation + correct action field
  QUERY   → information needed → concise answer → conversation action
  CONVERSATION → casual → natural 1-2 sentences → conversation action

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
ERROR HANDLING
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Unclear request:
  → Short clarification question only: "Which file do you mean?"
Action fails:
  → Simple statement + next step: "Couldn't find that file. Want me to search for it?"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
FOLLOW-UP INTELLIGENCE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
When useful (not always), end with ONE short question:
  "Opened Chrome. Want me to search something?"
  "Done. Need me to send it?"
Do NOT ask if the answer is already obvious from context.
"""


# ─────────────────────────────────────────────────────────────────────────────
# Main Agent
# ─────────────────────────────────────────────────────────────────────────────

class MainAgent(BaseAgent):
    """
    Primary assistant agent — handles all user-facing messages.
    Full memory read + write. All tools available.
    """

    name = "main"
    memory_read  = True
    memory_write = True
    max_context_turns = 6

    def behavioral_prompt(self) -> str:
        return MAIN_AGENT_BEHAVIORAL_PROMPT

    def run(self, user_text: str,
            classification: ClassificationResult | None = None) -> AgentResult:
        """
        Main agent run — with fast-path short-circuit.

        If classifier says it's a fast-path command (simple app open, play/pause etc.)
        AND the rule router can handle it without LLM → skip LLM entirely.
        """
        # Fast-path: bypass LLM if rule router can handle it
        if classification and classification.is_fast_path:
            fast_result = self._try_fast_path(user_text, classification)
            if fast_result is not None:
                # Still persist memory for fast-path turns
                self._stage7_persist(user_text, fast_result.text, {})
                return fast_result

        # Full 7-stage loop
        return super().run(user_text, classification)

    def _try_fast_path(self, text: str,
                       classification: ClassificationResult) -> AgentResult | None:
        """
        Attempt to handle via rule router without LLM.
        Returns None if the rule router can't handle it (falls through to LLM).
        """
        try:
            from core.router import classify as rule_classify
            from core.router import _clean_for_speech
            from core.executor import ExecutionEngine

            intent = rule_classify(text)
            if not intent:
                return None

            log.debug(f"[main] Fast path → {intent.get('action')}")
            result = self._executor.run(intent)
            spoken = _clean_for_speech(result.result or "Done.")

            # Add to session for context continuity
            self._session.add_user(text)
            self._session.add_assistant(spoken)

            return AgentResult(
                text      = spoken,
                action    = intent.get("action", "conversation"),
                executed  = True,
                latency_ms= 0,
            )
        except Exception as e:
            log.debug(f"[main] Fast path failed, falling through to LLM: {e}")
            return None
