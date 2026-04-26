"""
Friday v8 — Delegate Agent
============================
Layer 3 of the Friday multi-agent stack.

The Delegate Agent is spawned by AgentRuntime when a request is complex
enough to warrant parallel execution. It:

  1. Receives the original user request
  2. Calls TaskDecomposer → splits into N subtasks
  3. If strategy == "single" → hands off to MainAgent (no overhead)
  4. Spawns each subtask in its own thread (parallel execution)
  5. Waits for all threads to finish (respects depends_on DAG)
  6. Calls LLM once more to synthesise all results into one response
  7. Returns a single AgentResult back to AgentRuntime

Thread model:
  - Each subtask runs a lightweight SubtaskRunner (no full 7-stage loop)
  - SubtaskRunner uses the main agent's executor for tool calls
  - Max concurrency: 6 parallel subtasks (configurable)
  - Timeout per subtask: 20s (falls back to partial results)

Synthesis:
  - All subtask results collected into a structured prompt
  - One final LLM call with synthesis_hint produces the unified reply
  - Failed subtasks included as "[unavailable]" — never silently dropped

Design principle:
  Delegate is transparent to the user. They get one reply.
  They don't know or care that 3 things ran in parallel.
"""

from __future__ import annotations

import time
import threading
import concurrent.futures
from typing import Optional
from utils.logger import get_logger

from core.agents.base_agent import BaseAgent, AgentResult, AgentSession
from core.agents.task_decomposer import TaskDecomposer, DecompositionResult, Subtask

log = get_logger(__name__)

# Max parallel subtask workers
MAX_WORKERS = 6
# Per-subtask timeout (seconds)
SUBTASK_TIMEOUT = 20.0


# ─────────────────────────────────────────────────────────────────────────────
# Subtask result
# ─────────────────────────────────────────────────────────────────────────────

class SubtaskResult:
    def __init__(self, subtask_id: str, instruction: str,
                 result: str = "", error: str = "", latency_ms: float = 0):
        self.subtask_id  = subtask_id
        self.instruction = instruction
        self.result      = result
        self.error       = error
        self.latency_ms  = latency_ms
        self.ok          = bool(result and not error)

    def __repr__(self):
        status = "✓" if self.ok else "✗"
        return f"SubtaskResult({self.subtask_id} {status}: {self.result[:60]!r})"


# ─────────────────────────────────────────────────────────────────────────────
# Subtask runner (lightweight — no full 7-stage loop)
# ─────────────────────────────────────────────────────────────────────────────

class SubtaskRunner:
    """
    Runs a single subtask via the LLM + executor.
    Intentionally lightweight: no memory recall, no session persistence.
    The parent DelegateAgent owns memory for the full turn.
    """

    def __init__(self, llm_client, executor, system_prompt_prefix: str = ""):
        self._llm    = llm_client
        self._executor = executor
        self._prefix = system_prompt_prefix  # SOUL.md personality, passed down

    def run(self, subtask: Subtask, prior_results: dict[str, str] = None) -> SubtaskResult:
        t_start = time.perf_counter()
        instruction = subtask.instruction

        # Inject prior results for dependent tasks
        if prior_results and subtask.depends_on:
            context_lines = []
            for dep_id in subtask.depends_on:
                if dep_id in prior_results:
                    context_lines.append(f"[Result of {dep_id}]: {prior_results[dep_id]}")
            if context_lines:
                instruction = "\n".join(context_lines) + "\n\nTask: " + instruction

        try:
            import json

            system = (
                (self._prefix + "\n\n") if self._prefix else ""
            ) + (
                "You are a focused sub-agent. Execute the given task and return a JSON object:\n"
                '{"action": "<action_name_or_conversation>", "params": {}, "response": "<result>"}\n'
                "Be concise. This result will be combined with others."
            )

            resp = self._llm.chat.completions.create(
                model=self._get_model(),
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user",   "content": instruction},
                ],
                temperature=0.3,
                max_tokens=400,
            )
            raw = resp.choices[0].message.content.strip()

            # Strip markdown fences
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
                raw = raw.strip()

            intent = json.loads(raw)
            action = intent.get("action", "conversation")

            # Execute tool if needed
            if action != "conversation":
                try:
                    exec_result = self._executor.run(intent)
                    result_text = exec_result.result or intent.get("response", "")
                except Exception as exec_err:
                    log.warning(f"[subtask {subtask.id}] Executor error: {exec_err}")
                    result_text = intent.get("response", "")
            else:
                result_text = intent.get("response", "")

            ms = (time.perf_counter() - t_start) * 1000
            return SubtaskResult(
                subtask_id  = subtask.id,
                instruction = subtask.instruction,
                result      = result_text,
                latency_ms  = ms,
            )

        except Exception as e:
            ms = (time.perf_counter() - t_start) * 1000
            log.error(f"[subtask {subtask.id}] Failed: {e}")
            return SubtaskResult(
                subtask_id  = subtask.id,
                instruction = subtask.instruction,
                error       = str(e),
                latency_ms  = ms,
            )

    def _get_model(self) -> str:
        try:
            from utils.config import cfg
            return cfg["llm"]["model"]
        except Exception:
            return "llama-3.1-8b-instant"


# ─────────────────────────────────────────────────────────────────────────────
# Delegate Agent
# ─────────────────────────────────────────────────────────────────────────────

DELEGATE_BEHAVIORAL_PROMPT = """
## DELEGATE SYNTHESISER

You are combining results from multiple parallel sub-agents into ONE unified response.

Rules:
- Write as if YOU did everything — no mention of "sub-tasks" or "parallel agents"
- Apply the same tone rules as the main agent (COMMAND = short, CONVERSATION = 1-2 sentences)
- If one result is "[unavailable]", skip it gracefully — don't apologise
- Synthesise into the most natural, cohesive reply possible
- NEVER list raw sub-results — blend them into a flowing answer
"""


class DelegateAgent(BaseAgent):
    """
    Layer 3 multi-agent delegate.

    Routes simple requests directly to MainAgent (zero overhead).
    For complex requests: decomposes → parallel execution → synthesises.
    """

    name = "delegate"
    memory_read  = True
    memory_write = True
    max_context_turns = 6

    def __init__(self, llm_client, executor, workspace=None):
        super().__init__(llm_client, executor, workspace)
        self._decomposer = TaskDecomposer(llm_client)
        self._main_agent = None   # lazy-loaded to avoid circular import

    def behavioral_prompt(self) -> str:
        return DELEGATE_BEHAVIORAL_PROMPT

    # ── Main entry point ──────────────────────────────────────────────────────

    def run(self, user_text: str, classification=None) -> AgentResult:
        t_start = time.perf_counter()

        # Step 1: Decompose
        decomp = self._decomposer.decompose(user_text)
        log.info(
            f"[delegate] strategy={decomp.strategy} "
            f"subtasks={len(decomp.subtasks)}"
        )

        # Step 2: Single task → hand off to MainAgent (no overhead)
        if decomp.is_single:
            return self._run_via_main(user_text, classification)

        # Step 3: Execute subtasks in parallel (respecting DAG)
        subtask_results = self._execute_dag(decomp)

        # Step 4: Synthesise results
        final_text = self._synthesise(user_text, decomp, subtask_results)

        # Step 5: Persist memory for this turn
        self._stage7_persist(user_text, final_text, {})

        ms = (time.perf_counter() - t_start) * 1000
        log.info(f"[delegate] Done in {ms:.0f}ms — {len(subtask_results)} subtasks")

        return AgentResult(
            text       = final_text,
            action     = "conversation",
            executed   = True,
            latency_ms = ms,
        )

    # ── DAG executor ──────────────────────────────────────────────────────────

    def _execute_dag(self, decomp: DecompositionResult) -> list[SubtaskResult]:
        """
        Execute subtasks respecting depends_on DAG.

        Wave-based execution:
          - Wave 0: all subtasks with no dependencies (run in parallel)
          - Wave N: subtasks whose all deps are in completed set (run in parallel)
        """
        completed:   dict[str, str]        = {}   # id → result text
        all_results: list[SubtaskResult]   = []

        remaining = list(decomp.subtasks)
        runner    = self._make_runner()

        max_waves = len(decomp.subtasks) + 1  # safety ceiling

        for wave in range(max_waves):
            if not remaining:
                break

            # Find subtasks whose dependencies are all satisfied
            ready = [
                t for t in remaining
                if all(dep in completed for dep in t.depends_on)
            ]

            if not ready:
                # Circular dependency or stall — run everything remaining
                log.warning("[delegate] DAG stall — running remaining subtasks")
                ready = remaining

            remaining = [t for t in remaining if t not in ready]

            log.debug(
                f"[delegate] Wave {wave}: running {[t.id for t in ready]} in parallel"
            )

            # Run this wave in parallel
            wave_results = self._run_parallel_wave(runner, ready, completed)

            for r in wave_results:
                completed[r.subtask_id] = r.result if r.ok else "[unavailable]"
                all_results.append(r)

        return all_results

    def _run_parallel_wave(
        self,
        runner: SubtaskRunner,
        subtasks: list[Subtask],
        prior_results: dict[str, str],
    ) -> list[SubtaskResult]:
        """Run a set of independent subtasks in parallel threads."""
        if len(subtasks) == 1:
            # Single subtask — no threading overhead
            return [runner.run(subtasks[0], prior_results)]

        results = []
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(len(subtasks), MAX_WORKERS),
            thread_name_prefix="friday-subtask",
        ) as pool:
            futures = {
                pool.submit(runner.run, st, dict(prior_results)): st
                for st in subtasks
            }
            for future in concurrent.futures.as_completed(
                futures, timeout=SUBTASK_TIMEOUT
            ):
                st = futures[future]
                try:
                    results.append(future.result())
                except concurrent.futures.TimeoutError:
                    log.warning(f"[delegate] Subtask {st.id} timed out")
                    results.append(SubtaskResult(
                        subtask_id  = st.id,
                        instruction = st.instruction,
                        error       = "timeout",
                    ))
                except Exception as e:
                    log.error(f"[delegate] Subtask {st.id} exception: {e}")
                    results.append(SubtaskResult(
                        subtask_id  = st.id,
                        instruction = st.instruction,
                        error       = str(e),
                    ))

        return results

    # ── Synthesiser ───────────────────────────────────────────────────────────

    def _synthesise(
        self,
        original_request: str,
        decomp: DecompositionResult,
        results: list[SubtaskResult],
    ) -> str:
        """
        One final LLM call to blend all subtask results into a single reply.
        """
        # Build results block
        result_lines = []
        for r in sorted(results, key=lambda x: x.subtask_id):
            status = r.result if r.ok else "[unavailable]"
            result_lines.append(f"[{r.subtask_id}] {r.instruction}\nResult: {status}")

        results_block = "\n\n".join(result_lines)

        synthesis_prompt = (
            f"Original request: {original_request}\n\n"
            f"Synthesis hint: {decomp.synthesis_hint}\n\n"
            f"Sub-agent results:\n{results_block}\n\n"
            f"Now synthesise these into one unified, natural reply."
        )

        # Build system prompt (SOUL.md + behavioral)
        system_parts = []
        if self._workspace:
            try:
                prefix = self._workspace.state.build_system_prompt_prefix()
                if prefix.strip():
                    system_parts.append(prefix)
            except Exception:
                pass
        system_parts.append(DELEGATE_BEHAVIORAL_PROMPT)
        system_prompt = "\n\n".join(system_parts)

        try:
            resp = self._llm.chat.completions.create(
                model=self._get_model(),
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user",   "content": synthesis_prompt},
                ],
                temperature=0.3,
                max_tokens=600,
            )
            return resp.choices[0].message.content.strip()
        except Exception as e:
            log.error(f"[delegate] Synthesis failed: {e}")
            # Fallback: concatenate non-empty results
            return " ".join(r.result for r in results if r.ok) or "Couldn't complete that request."

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _run_via_main(self, user_text: str, classification) -> AgentResult:
        """Delegate single-task requests to MainAgent without decomposer overhead."""
        if self._main_agent is None:
            from core.agents.main_agent import MainAgent
            self._main_agent = MainAgent(self._llm, self._executor, self._workspace)
        log.debug("[delegate] Single task — handing to MainAgent")
        return self._main_agent.run(user_text, classification)

    def _make_runner(self) -> SubtaskRunner:
        prefix = ""
        if self._workspace:
            try:
                prefix = self._workspace.state.build_system_prompt_prefix()
            except Exception:
                pass
        return SubtaskRunner(self._llm, self._executor, prefix)
