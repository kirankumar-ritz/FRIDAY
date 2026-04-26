"""
Friday v8 — Base Agent (OpenClaw 7-Stage Loop)
===============================================
Every agent in Friday inherits from BaseAgent.
Each agent is a fully scoped brain with its own:
  - workspace (session store, state directory)
  - context window (separate from other agents)
  - memory access profile (read/write or read-only)
  - tool permissions (which actions it can run)
  - behavioral prompt (personality for that agent type)

The 7-stage loop (OpenClaw architecture):
  Stage 1: Receive message + classification result
  Stage 2: Recall memory (keyword search SQLite)
  Stage 3: Assemble context (history + memory + workspace + skills)
  Stage 4: Classify intent → shape response style
  Stage 5: LLM call (with assembled context)
  Stage 6: Execute tool calls from LLM response
  Stage 7: Persist state (store new facts, update session)

Agents do NOT share state.
The AgentRuntime routes each message to one agent, which owns
the full loop for that turn.
"""

from __future__ import annotations

import time
import threading
from abc import ABC, abstractmethod
from typing import Optional
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Agent session (per-agent isolated context)
# ─────────────────────────────────────────────────────────────────────────────

class AgentSession:
    """
    Isolated context window for one agent.
    Agents never share sessions — this is the OpenClaw isolation guarantee.
    """
    def __init__(self, agent_name: str, max_turns: int = 6):
        self.agent_name = agent_name
        self.max_turns  = max_turns
        self._history:  list[dict] = []
        self._lock      = threading.Lock()
        self.created_at = time.time()
        self.last_turn  = time.time()

    def add_user(self, text: str):
        with self._lock:
            self._history.append({"role": "user", "content": text})
            self._trim()
        self.last_turn = time.time()

    def add_assistant(self, text: str):
        with self._lock:
            self._history.append({"role": "assistant", "content": text})
            self._trim()

    def get_history(self) -> list[dict]:
        with self._lock:
            return list(self._history)

    def replace_history(self, messages: list[dict]):
        with self._lock:
            cleaned = []
            for msg in messages:
                role = msg.get("role")
                content = (msg.get("content") or "").strip()
                if role in ("user", "assistant") and content:
                    cleaned.append({"role": role, "content": content})
            max_msgs = self.max_turns * 2
            self._history = cleaned[-max_msgs:]

    def _trim(self):
        # Keep only last N turns (user + assistant pairs)
        max_msgs = self.max_turns * 2
        if len(self._history) > max_msgs:
            self._history = self._history[-max_msgs:]

    def clear(self):
        with self._lock:
            self._history.clear()

    @property
    def turn_count(self) -> int:
        with self._lock:
            return len([m for m in self._history if m["role"] == "user"])


# ─────────────────────────────────────────────────────────────────────────────
# Agent result
# ─────────────────────────────────────────────────────────────────────────────

class AgentResult:
    def __init__(self, text: str, action: str = "conversation",
                 executed: bool = False, latency_ms: float = 0):
        self.text        = text         # spoken/chat reply
        self.action      = action       # what action was taken
        self.executed    = executed     # True if a tool was called
        self.latency_ms  = latency_ms

    def __str__(self):
        return self.text


# ─────────────────────────────────────────────────────────────────────────────
# Base agent
# ─────────────────────────────────────────────────────────────────────────────

class BaseAgent(ABC):
    """
    Abstract base class for all Friday agents.
    Subclasses implement: name, behavioral_prompt(), and optionally
    override individual stages of the 7-stage loop.
    """

    name: str = "base"

    # Memory access — subclasses override
    memory_read:  bool = True
    memory_write: bool = True

    # Context window size for this agent
    max_context_turns: int = 6

    def __init__(self, llm_client, executor, workspace=None):
        self._llm       = llm_client    # openai-compatible client
        self._executor  = executor      # ExecutionEngine
        self._workspace = workspace     # WorkspaceLoader (optional)
        self._session   = AgentSession(self.name, self.max_context_turns)
        self._skills    = None

        try:
            from core.skills_engine import get_skills_engine
            self._skills = get_skills_engine()
        except Exception:
            pass

    # ── Abstract methods (subclasses must implement) ─────────────────────────

    @abstractmethod
    def behavioral_prompt(self) -> str:
        """
        Returns the agent-specific system prompt section.
        This is the personality + mode rules for this agent type.
        Injected after SOUL.md in stage 3.
        """
        ...

    # ── The 7-stage loop (public entry point) ─────────────────────────────────

    def run(self, user_text: str,
            classification=None) -> AgentResult:
        """
        Full 7-stage OpenClaw loop for one turn.
        classification: ClassificationResult from IntentClassifier (pre-computed)
        """
        t_start = time.perf_counter()

        # Stage 1: Receive
        log.debug(f"[{self.name}] Stage 1 — receive: {user_text[:60]}")
        user_text = user_text.strip()

        # Stage 2: Memory recall
        memory_context = self._stage2_recall(user_text)

        # Stage 3: Assemble full context
        system_prompt = self._stage3_assemble(user_text, memory_context, classification)

        # Stage 4: Shape response style from classification
        style_hint = ""
        if classification:
            style_hint = classification.response_style_hint()
            # Append style hint as the final line of system prompt
            system_prompt += f"\n\nFOR THIS TURN: {style_hint}"

        # Stage 5: LLM call
        self._session.add_user(user_text)
        intent, raw_response = self._stage5_llm(system_prompt, user_text)

        # Stage 6: Execute tool
        result_text = self._stage6_execute(intent, raw_response)

        # Stage 7: Persist state
        self._stage7_persist(user_text, result_text, intent)

        latency_ms = (time.perf_counter() - t_start) * 1000
        log.debug(f"[{self.name}] Done in {latency_ms:.0f}ms — {result_text[:60]}")

        return AgentResult(
            text       = result_text,
            action     = intent.get("action", "conversation"),
            executed   = intent.get("action", "conversation") != "conversation",
            latency_ms = latency_ms,
        )

    # ── Stage 2: Memory recall ────────────────────────────────────────────────

    def _stage2_recall(self, text: str) -> str:
        if not self.memory_read:
            return ""
        try:
            from core.memory_db import build_context_for_prompt
            return build_context_for_prompt(text)
        except Exception as e:
            log.debug(f"[{self.name}] Memory recall skipped: {e}")
            return ""

    # ── Stage 3: Context assembly ─────────────────────────────────────────────

    def _stage3_assemble(self, user_text: str,
                         memory_context: str,
                         classification=None) -> str:
        parts = []

        # 1. Workspace personality (SOUL.md + USER.md + MEMORY.md)
        if self._workspace:
            try:
                prefix = self._workspace.state.build_system_prompt_prefix()
                if prefix.strip():
                    parts.append(prefix)
            except Exception:
                pass

        # 2. Agent-specific behavioral prompt
        bp = self.behavioral_prompt()
        if bp:
            parts.append(bp)

        # 3. Actions block (tool routing — from LLMEngine)
        try:
            from core.llm import ACTIONS_BLOCK
            parts.append(ACTIONS_BLOCK)
        except Exception:
            pass

        # 4. Memory context
        if memory_context:
            parts.append(memory_context)

        # 5. Skills block
        if self._skills:
            try:
                sb = self._skills.build_prompt_block()
                if sb:
                    parts.append(sb)
            except Exception:
                pass

        return "\n\n".join(parts)

    # ── Stage 5: LLM call ─────────────────────────────────────────────────────

    def _stage5_llm(self, system_prompt: str,
                    user_text: str) -> tuple[dict, str]:
        import json

        messages = [{"role": "system", "content": system_prompt}]
        messages += self._session.get_history()

        for attempt in range(3):
            try:
                resp = self._llm.chat.completions.create(
                    model       = self._get_model(),
                    messages    = messages,
                    temperature = 0.3,
                    max_tokens  = self._get_max_tokens(),
                )
                raw = resp.choices[0].message.content.strip()

                # Strip markdown code fences if present
                if raw.startswith("```"):
                    raw = raw.split("```")[1]
                    if raw.startswith("json"):
                        raw = raw[4:]

                intent = json.loads(raw.strip())
                self._session.add_assistant(intent.get("response", ""))
                return intent, raw

            except json.JSONDecodeError:
                return self._fallback("Could you rephrase that?"), ""
            except Exception as e:
                err = str(e).lower()
                if "429" in err or "rate" in err:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if "timeout" in err:
                    return self._fallback("Took too long, try again."), ""
                log.error(f"[{self.name}] LLM error: {e}")
                return self._fallback("Something went wrong."), ""

        return self._fallback("Service busy."), ""

    # ── Stage 6: Execute ──────────────────────────────────────────────────────

    def _stage6_execute(self, intent: dict, raw: str) -> str:
        action   = intent.get("action", "conversation")
        params   = intent.get("params", {})
        response = intent.get("response", "")

        if action == "conversation":
            return response

        try:
            result = self._executor.run(intent)
            # Prefer executor result if it has content; else use LLM response field
            return result.result if result.result else response
        except Exception as e:
            log.error(f"[{self.name}] Executor error: {e}")
            return response or "Something went wrong."

    # ── Stage 7: Persist ──────────────────────────────────────────────────────

    def _stage7_persist(self, user_text: str, result: str, intent: dict):
        if not self.memory_write:
            return
        try:
            from core.memory_db import auto_extract_and_store
            auto_extract_and_store(user_text)
        except Exception:
            pass

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _get_model(self) -> str:
        try:
            from utils.config import cfg
            return cfg["llm"]["model"]
        except Exception:
            return "llama-3.1-8b-instant"

    def _get_max_tokens(self) -> int:
        try:
            from utils.config import cfg
            return cfg["llm"].get("max_tokens", 512)
        except Exception:
            return 512

    @staticmethod
    def _fallback(msg: str) -> dict:
        return {"action": "conversation", "params": {}, "response": msg}

    @property
    def session(self) -> AgentSession:
        return self._session
