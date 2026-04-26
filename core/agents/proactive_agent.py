"""
Friday v8 — Proactive Agent
=============================
Autonomous background agent that runs HEARTBEAT.md tasks on schedule.
No user message needed — wakes on cron, runs task, delivers result, sleeps.

Key differences from MainAgent:
  - memory_write = False (read-only — doesn't pollute memory with background tasks)
  - No user session (no conversational context)
  - Task is the plain-English job description from HEARTBEAT.md
  - Output routed to voice / telegram / discord / silent per job config
  - Bypasses fast-path — always goes through LLM for intelligent task execution

The OpenClaw proactive agent bypasses the Command Queue entirely —
it wakes on its own schedule and runs independently of user turns.

Behavioral prompt is minimal — this agent is a *doer*, not a talker.
"""

from __future__ import annotations

import time
from core.agents.base_agent import BaseAgent, AgentResult, AgentSession
from utils.logger import get_logger

log = get_logger(__name__)


PROACTIVE_BEHAVIORAL_PROMPT = """
## BEHAVIORAL CONTROL — PROACTIVE AGENT

You are running autonomously as a background task — no user is waiting for you.
Your job is to execute the scheduled task and deliver a clean, brief result.

Rules:
- Execute the task completely and correctly
- Response field: 1–3 sentences MAXIMUM
- Factual, direct, no filler
- If task produces data (weather, news, battery), present it clearly
- If task is maintenance (memory consolidation), respond with empty string
- Never ask follow-up questions — there is no one to answer them
- Never say "I have completed" or "Task done" — just deliver the result

Output tone: calm briefing voice, not conversational. Like a status report
from a competent operator, not a chatbot.

Examples:
  Task: "Give me a morning briefing"
  → "Good morning. It's 24°C in Bengaluru, partly cloudy.
     Top story: [headline]. You have no pending tasks in memory."

  Task: "Check battery level, warn if below 20%"
  → "Battery at 14% and not charging." (only if actually low)
  → "" (empty — stay silent if battery is fine)

  Task: "Fetch top 3 news headlines"
  → "Here are today's top stories: [1], [2], [3]."
"""


class ProactiveAgent(BaseAgent):
    """
    Background cron agent — runs HEARTBEAT.md tasks without user interaction.
    Read-only memory access. No conversational session.
    """

    name = "proactive"
    memory_read  = True
    memory_write = False   # proactive tasks don't write to memory
    max_context_turns = 2  # minimal context — each job is self-contained

    def __init__(self, llm_client, executor, workspace=None):
        super().__init__(llm_client, executor, workspace)
        # Proactive agent has its own separate session per job
        # (not shared with main agent)
        self._job_sessions: dict[str, AgentSession] = {}

    def behavioral_prompt(self) -> str:
        return PROACTIVE_BEHAVIORAL_PROMPT

    def run_job(self, job_name: str, task: str,
                output: str = "voice") -> AgentResult:
        """
        Run one HEARTBEAT.md job.
        job_name: identifier (e.g. "morning_briefing")
        task:     plain English description (from HEARTBEAT.md)
        output:   voice | telegram | discord | silent
        """
        log.info(f"[proactive] Running job '{job_name}': {task[:60]}")
        t_start = time.perf_counter()

        # Each job gets its own isolated session
        if job_name not in self._job_sessions:
            self._job_sessions[job_name] = AgentSession(
                f"proactive:{job_name}", max_turns=2
            )
        self._session = self._job_sessions[job_name]

        # Stage 2: recall relevant memory for this task
        memory_context = self._stage2_recall(task)

        # Stage 3: assemble context with proactive behavioral prompt
        system_prompt  = self._stage3_assemble(task, memory_context, classification=None)
        system_prompt += f"\n\nFOR THIS TURN: You are running scheduled job '{job_name}'. {PROACTIVE_BEHAVIORAL_PROMPT}"

        # Stage 5: LLM executes the task
        self._session.add_user(f"[SCHEDULED JOB: {job_name}] {task}")
        intent, _ = self._stage5_llm(system_prompt, task)

        # Stage 6: execute any tool calls
        result_text = self._stage6_execute(intent, "")

        # Silent jobs return empty string
        if output == "silent" or not result_text.strip():
            return AgentResult(text="", action=intent.get("action", "conversation"),
                               executed=True,
                               latency_ms=(time.perf_counter() - t_start) * 1000)

        latency_ms = (time.perf_counter() - t_start) * 1000
        log.info(f"[proactive] Job '{job_name}' done in {latency_ms:.0f}ms")

        return AgentResult(
            text       = result_text,
            action     = intent.get("action", "conversation"),
            executed   = True,
            latency_ms = latency_ms,
        )

    def run(self, user_text: str, classification=None) -> AgentResult:
        """Standard run — wraps run_job for compatibility with BaseAgent."""
        return self.run_job("adhoc", user_text, output="voice")
