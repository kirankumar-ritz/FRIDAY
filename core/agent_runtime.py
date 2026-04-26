"""
Friday v8 — Agent Runtime
==========================
The central orchestrator between channels and agents.

Responsibilities:
  1. Receives messages from InputRouter (voice / chat / text)
  2. Runs IntentClassifier (pre-LLM, < 1ms)
  3. Routes to the correct agent based on AGENTS.md rules
  4. Manages Command Queue — serialises concurrent messages
     (prevents state corruption when multiple channels fire at once)
  5. Returns AgentResult to OutputRouter for delivery

Command Queue (OpenClaw pattern):
  Messages are processed one at a time per session.
  If a second message arrives while the first is running:
    → it's queued, not dropped
    → processed immediately after current turn completes
  This prevents race conditions in memory writes and session state.

Agent routing (from AGENTS.md):
  Pattern match → agent name → instantiated agent from registry.
  Falls through to 'main' if no pattern matches.
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Callable, Optional
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Message envelope (what goes into the command queue)
# ─────────────────────────────────────────────────────────────────────────────

class Message:
    def __init__(self, text: str, source: str = "voice",
                 callback: Optional[Callable[[str], None]] = None,
                 context: Optional[list[dict]] = None):
        self.text      = text
        self.source    = source    # voice | telegram | discord | whatsapp | text
        self.callback  = callback  # called with result string when done
        self.context   = list(context or [])
        self.queued_at = time.time()
        self._result_event = threading.Event()
        self._result: str = ""

    def set_result(self, text: str):
        self._result = text
        self._result_event.set()
        if self.callback:
            try:
                self.callback(text)
            except Exception as e:
                log.error(f"Message callback error: {e}")

    def wait(self, timeout: float = 30.0) -> str:
        """Block until result is ready (used by synchronous callers)."""
        self._result_event.wait(timeout=timeout)
        return self._result


# ─────────────────────────────────────────────────────────────────────────────
# Agent Registry
# ─────────────────────────────────────────────────────────────────────────────

class AgentRegistry:
    """
    Holds instantiated agent objects.
    Agents are singletons — one instance per agent type.
    They maintain their own session state internally.
    """
    def __init__(self):
        self._agents: dict[str, object] = {}

    def register(self, agent):
        self._agents[agent.name] = agent
        log.info(f"Agent registered: {agent.name}")

    def get(self, name: str):
        return self._agents.get(name)

    def list_names(self) -> list[str]:
        return list(self._agents.keys())


# ─────────────────────────────────────────────────────────────────────────────
# AGENTS.md routing parser
# ─────────────────────────────────────────────────────────────────────────────

import re as _re

def _parse_routing_rules(agents_md_text: str) -> list[tuple[str, str]]:
    """
    Parse routing rules from AGENTS.md.
    Format: [pattern] → [agent_name]
    Returns list of (pattern, agent_name) tuples.
    """
    rules  = []
    if not agents_md_text:
        return rules

    for line in agents_md_text.splitlines():
        line = line.strip()
        # Match: [pattern] → agent_name  or  [pattern] -> agent_name
        m = _re.match(r"\[(.+?)\]\s*[→>-]+\s*(\w+)", line)
        if m:
            pattern   = m.group(1).strip()
            agent_name = m.group(2).strip()
            if agent_name != "default":
                rules.append((pattern, agent_name))
    return rules


def _route_by_rules(text: str,
                    rules: list[tuple[str, str]],
                    default: str = "main") -> str:
    """Apply routing rules, first match wins."""
    t = text.lower()
    for pattern, agent_name in rules:
        # Pattern is pipe-separated keywords
        keywords = [k.strip() for k in pattern.split("|")]
        if any(kw in t for kw in keywords):
            return agent_name
    return default


# ─────────────────────────────────────────────────────────────────────────────
# Agent Runtime
# ─────────────────────────────────────────────────────────────────────────────

class AgentRuntime:
    """
    Central message router with command queue.
    Instantiate once at startup, then call .submit() for every user message.
    """

    def __init__(self, registry: AgentRegistry, workspace=None):
        self._registry   = registry
        self._workspace  = workspace
        self._queue:     queue.Queue[Message] = queue.Queue()
        self._stop       = threading.Event()
        self._classifier = None
        self._routing_rules: list[tuple[str, str]] = []
        self._lock       = threading.Lock()

        # Load classifier
        try:
            from core.intent_classifier import get_classifier
            self._classifier = get_classifier()
        except Exception as e:
            log.warning(f"IntentClassifier unavailable: {e}")

        # Load routing rules from AGENTS.md
        self._reload_routing_rules()

        # Watch for AGENTS.md changes
        if workspace:
            self._start_agents_watcher()

    def _reload_routing_rules(self):
        try:
            agents_raw = None
            if self._workspace:
                agents_raw = self._workspace.state.agents_raw
            else:
                # Read directly from file (used when workspace=None in tests/CLI)
                from pathlib import Path
                agents_path = Path(__file__).parent.parent / "workspace" / "AGENTS.md"
                if agents_path.exists():
                    agents_raw = agents_path.read_text()

            if agents_raw:
                rules = _parse_routing_rules(agents_raw)
                with self._lock:
                    self._routing_rules = rules
                log.debug(f"Routing rules loaded: {len(rules)}")
        except Exception as e:
            log.warning(f"Could not load routing rules: {e}")

    def _start_agents_watcher(self):
        """Re-parse AGENTS.md whenever workspace reloads."""
        def _watch():
            last_mtime = 0
            while not self._stop.is_set():
                time.sleep(5)
                try:
                    import os
                    from pathlib import Path
                    agents_path = Path(__file__).parent.parent / "workspace" / "AGENTS.md"
                    mtime = agents_path.stat().st_mtime if agents_path.exists() else 0
                    if mtime != last_mtime:
                        last_mtime = mtime
                        self._reload_routing_rules()
                        log.info("AGENTS.md routing rules reloaded")
                except Exception:
                    pass
        threading.Thread(target=_watch, daemon=True, name="AgentsMdWatcher").start()

    # ── Public API ────────────────────────────────────────────────────────────

    def submit(self, text: str, source: str = "voice",
               callback: Optional[Callable[[str], None]] = None,
               context: Optional[list[dict]] = None) -> Message:
        """
        Submit a message for processing.
        Non-blocking — returns a Message object immediately.
        Call msg.wait() to block until result is ready.
        """
        msg = Message(text=text, source=source, callback=callback, context=context)
        self._queue.put(msg)
        return msg

    def submit_sync(self, text: str, source: str = "voice",
                    timeout: float = 30.0,
                    context: Optional[list[dict]] = None) -> str:
        """
        Submit a message and block until result is ready.
        Used by InputRouter for synchronous voice/text flow.
        """
        msg = self.submit(text, source, context=context)
        return msg.wait(timeout=timeout)

    def process(self, text: str, context: Optional[list[dict]] = None,
                source: str = "voice", timeout: float = 30.0) -> str:
        return self.submit_sync(text, source=source, timeout=timeout, context=context)

    def start(self):
        """Start the command queue worker thread."""
        self._worker = threading.Thread(
            target=self._process_loop,
            daemon=True,
            name="AgentRuntime"
        )
        self._worker.start()
        log.info(f"AgentRuntime started — agents: {self._registry.list_names()}")

    def stop(self):
        self._stop.set()

    # ── Queue worker ──────────────────────────────────────────────────────────

    def _process_loop(self):
        """
        Command Queue worker — processes one message at a time.
        Concurrent messages are serialised here (OpenClaw pattern).
        """
        while not self._stop.is_set():
            try:
                msg = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue

            try:
                result = self._process_one(msg)
                msg.set_result(result)
            except Exception as e:
                log.error(f"AgentRuntime process error: {e}", exc_info=True)
                msg.set_result("Something went wrong.")
            finally:
                self._queue.task_done()

    def _process_one(self, msg: Message) -> str:
        """Route one message through classifier → agent → result."""
        text = msg.text.strip()
        if not text:
            return ""

        # Stage 1: Pre-LLM classification (< 1ms)
        classification = None
        if self._classifier:
            classification = self._classifier.classify(text)
            log.debug(
                f"[Runtime] '{text[:40]}' → {classification.mode} "
                f"fast={classification.is_fast_path}"
            )

        # Stage 2: Route to correct agent
        agent_name = self._select_agent(text, classification)
        agent      = self._registry.get(agent_name)

        if agent is None:
            log.warning(f"Agent '{agent_name}' not found, falling back to main")
            agent = self._registry.get("main")

        if agent is None:
            return "No agent available."

        # Stage 2.5: Inject external context ONLY when agent session is empty
        # (e.g. first turn from a new channel, or after context reset)
        # Never replace an existing session — that creates split-brain state
        # where agent memory and ContextTracker diverge.
        if msg.context:
            try:
                agent_session = getattr(agent, "session", None)
                if agent_session and hasattr(agent_session, "replace_history"):
                    if agent_session.turn_count == 0:
                        # Empty session — safe to seed with external context
                        agent_session.replace_history(msg.context)
                        log.debug(f"[Runtime] Seeded agent session with {len(msg.context)} context msgs")
                    # else: session already has history — don't clobber it
            except Exception as e:
                log.debug(f"[Runtime] Context injection skipped: {e}")

        # Stage 3: Run agent 7-stage loop
        result = agent.run(text, classification=classification)
        return result.text

    def _select_agent(self, text: str, classification) -> str:
        """
        Select the right agent for this message.
        Priority: AGENTS.md routing rules → fallback to 'main'
        """
        with self._lock:
            rules = list(self._routing_rules)

        selected = _route_by_rules(text, rules, default="main")

        # If selected agent doesn't exist in registry, fall back
        if not self._registry.get(selected):
            selected = "main"

        log.debug(f"[Runtime] Routed to agent: {selected}")
        return selected

    def get_queue_depth(self) -> int:
        return self._queue.qsize()

    def get_agent(self, name: str):
        return self._registry.get(name)


# ─────────────────────────────────────────────────────────────────────────────
# Factory — builds and wires the full runtime
# ─────────────────────────────────────────────────────────────────────────────

def build_agent_runtime(llm_client, executor,
                        workspace=None) -> AgentRuntime:
    """
    Build the AgentRuntime with Main + Proactive + Delegate agents registered.
    Called once from engine_loop in main.py.

    Agent tier summary:
      main      — Phase 1: default personal assistant
      proactive — Phase 1: scheduled background jobs (HEARTBEAT.md)
      delegate  — Layer 3: parallel task decomposition + synthesis
    """
    from core.agents.main_agent       import MainAgent
    from core.agents.proactive_agent  import ProactiveAgent
    from core.agents.delegate_agent   import DelegateAgent

    registry = AgentRegistry()

    # Phase 1 agents
    registry.register(MainAgent(llm_client, executor, workspace))
    registry.register(ProactiveAgent(llm_client, executor, workspace))

    # Layer 3 — Delegate (parallel multi-task)
    registry.register(DelegateAgent(llm_client, executor, workspace))

    runtime = AgentRuntime(registry, workspace=workspace)
    runtime.start()

    log.info("AgentRuntime built — Main + Proactive + Delegate agents online")
    return runtime
