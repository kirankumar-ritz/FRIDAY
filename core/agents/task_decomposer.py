"""
Friday v8 — Task Decomposer
============================
Takes a complex user request and splits it into parallel subtasks
using the LLM. Each subtask is self-contained and can be executed
independently by the DelegateAgent.

Design principles:
  - Decompose only when genuinely parallelisable (2+ independent subtasks)
  - Single-step requests pass through unchanged (no fake decomposition)
  - Each subtask has: id, instruction, depends_on (for DAG ordering)
  - Fast: one LLM call, lightweight JSON schema

Subtask schema:
  {
    "id": "t1",
    "instruction": "What is the weather in Bengaluru?",
    "depends_on": []          # empty = can run immediately
  }

Output schema:
  {
    "strategy": "parallel" | "sequential" | "single",
    "subtasks": [ ... ],
    "synthesis_hint": "Combine weather and news into a morning briefing."
  }
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Optional
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Subtask dataclass
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class Subtask:
    id:          str
    instruction: str
    depends_on:  list[str] = field(default_factory=list)

    def __repr__(self):
        return f"Subtask({self.id!r}: {self.instruction[:50]!r})"


@dataclass
class DecompositionResult:
    strategy:       str          # "parallel" | "sequential" | "single"
    subtasks:       list[Subtask]
    synthesis_hint: str = ""
    raw:            str = ""

    @property
    def is_single(self) -> bool:
        return self.strategy == "single" or len(self.subtasks) <= 1

    @property
    def parallelisable(self) -> list[Subtask]:
        """Return subtasks that have no unresolved dependencies."""
        return [t for t in self.subtasks if not t.depends_on]

    def subtasks_depending_on(self, task_id: str) -> list[Subtask]:
        return [t for t in self.subtasks if task_id in t.depends_on]


# ─────────────────────────────────────────────────────────────────────────────
# Decomposer prompt
# ─────────────────────────────────────────────────────────────────────────────

DECOMPOSER_SYSTEM = """
You are a task decomposition engine for an AI assistant called Friday.

Your job: decide whether a user request can be split into independent parallel subtasks.

## Rules

1. **Only decompose if there are 2+ genuinely independent subtasks.**
   A single question → strategy: "single", one subtask.

2. **Independent = one subtask's answer doesn't depend on another's.**
   "Weather and news" → parallel (both independent).
   "Search for the CEO, then email them" → sequential (email depends on search result).

3. **Each subtask must be a complete, self-contained instruction.**
   Include all context needed. Don't use pronouns like "it" or "that".

4. **depends_on**: list of subtask IDs this task needs to wait for.
   Empty list = can start immediately.

5. **synthesis_hint**: one sentence telling the synthesiser how to combine results.

## Output format — ONLY valid JSON, no markdown, no preamble:

{
  "strategy": "parallel" | "sequential" | "single",
  "subtasks": [
    {"id": "t1", "instruction": "...", "depends_on": []},
    {"id": "t2", "instruction": "...", "depends_on": []}
  ],
  "synthesis_hint": "..."
}

## Examples

User: "What's the weather today?"
Output: {"strategy":"single","subtasks":[{"id":"t1","instruction":"What is the weather today?","depends_on":[]}],"synthesis_hint":"Return the weather directly."}

User: "Give me a morning briefing — weather, top news, and my calendar for today"
Output: {"strategy":"parallel","subtasks":[{"id":"t1","instruction":"What is the current weather?","depends_on":[]},{"id":"t2","instruction":"What are today's top news headlines?","depends_on":[]},{"id":"t3","instruction":"What is on the calendar for today?","depends_on":[]}],"synthesis_hint":"Combine into a concise morning briefing: weather first, then news, then calendar."}

User: "Search for the best Italian restaurants near me, then book a table at the top result"
Output: {"strategy":"sequential","subtasks":[{"id":"t1","instruction":"Search for the best Italian restaurants near my current location.","depends_on":[]},{"id":"t2","instruction":"Book a table at the top-rated Italian restaurant found in the previous search.","depends_on":["t1"]}],"synthesis_hint":"Confirm the restaurant name and booking details."}
"""


# ─────────────────────────────────────────────────────────────────────────────
# TaskDecomposer
# ─────────────────────────────────────────────────────────────────────────────

class TaskDecomposer:
    """
    Uses the LLM to split a complex user request into parallel/sequential subtasks.
    """

    def __init__(self, llm_client):
        self._llm = llm_client

    def decompose(self, user_text: str) -> DecompositionResult:
        """
        Decompose user_text into subtasks.
        Returns a DecompositionResult — always safe to call,
        falls back to single-task passthrough on any error.
        """
        t_start = time.perf_counter()

        try:
            result = self._call_llm(user_text)
            ms = (time.perf_counter() - t_start) * 1000
            log.debug(
                f"[decomposer] '{user_text[:50]}' → "
                f"strategy={result.strategy}, subtasks={len(result.subtasks)}, "
                f"latency={ms:.0f}ms"
            )
            return result
        except Exception as e:
            log.warning(f"[decomposer] Fallback to single: {e}")
            return self._single_fallback(user_text)

    def _call_llm(self, user_text: str) -> DecompositionResult:
        model = self._get_model()
        resp = self._llm.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": DECOMPOSER_SYSTEM},
                {"role": "user",   "content": user_text},
            ],
            temperature=0.0,
            max_tokens=512,
        )
        raw = resp.choices[0].message.content.strip()

        # Strip markdown fences if present
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
            raw = raw.strip()

        return self._parse(raw)

    def _parse(self, raw: str) -> DecompositionResult:
        data = json.loads(raw)

        strategy       = data.get("strategy", "single")
        synthesis_hint = data.get("synthesis_hint", "")
        raw_subtasks   = data.get("subtasks", [])

        subtasks = [
            Subtask(
                id          = st["id"],
                instruction = st["instruction"],
                depends_on  = st.get("depends_on", []),
            )
            for st in raw_subtasks
            if "id" in st and "instruction" in st
        ]

        # Safety: if no subtasks parsed, treat as single
        if not subtasks:
            strategy = "single"

        return DecompositionResult(
            strategy       = strategy,
            subtasks       = subtasks,
            synthesis_hint = synthesis_hint,
            raw            = raw,
        )

    @staticmethod
    def _single_fallback(user_text: str) -> DecompositionResult:
        return DecompositionResult(
            strategy  = "single",
            subtasks  = [Subtask(id="t1", instruction=user_text, depends_on=[])],
            synthesis_hint = "Return the result directly.",
        )

    def _get_model(self) -> str:
        try:
            from utils.config import cfg
            return cfg["llm"]["model"]
        except Exception:
            return "llama-3.1-8b-instant"
