"""
Friday v8 — Workspace Engine
=============================
Loads and hot-reloads the workspace markdown files that define
Friday's personality, agent rules, proactive schedule, and user profile.

OpenClaw equivalent: ~/.openclaw/workspace/
Friday equivalent:   ./workspace/

Files managed:
  SOUL.md       — personality, voice, tone injected into every LLM call
  AGENTS.md     — agent roster, routing rules, per-agent config
  HEARTBEAT.md  — proactive cron job definitions in plain English
  USER.md       — user profile, preferences, known contacts
  MEMORY.md     — permanent facts always injected into context

Design rules:
  - Every file is optional — Friday degrades gracefully if missing
  - Hot-reload: watcher thread checks mtime every 5 seconds
  - Thread-safe: all reads go through a RLock
  - Parsed sections are cached — zero disk I/O on every LLM call
  - HEARTBEAT.md changes are signalled to the cron scheduler immediately
"""

from __future__ import annotations

import re
import time
import threading
from pathlib import Path
from typing import Optional, Callable
from utils.logger import get_logger

log = get_logger(__name__)

WORKSPACE_DIR = Path(__file__).parent.parent / "workspace"

# ─────────────────────────────────────────────────────────────────────────────
# Data models
# ─────────────────────────────────────────────────────────────────────────────

class HeartbeatJob:
    """
    One parsed job from HEARTBEAT.md.
    """
    def __init__(self, name: str, schedule: str, task: str,
                 output: str = "voice", enabled: bool = True):
        self.name     = name
        self.schedule = schedule   # "HH:MM" | "*/N" | "weekdays"
        self.task     = task       # plain English — passed to LLM/executor
        self.output   = output     # voice | telegram | discord | silent
        self.enabled  = enabled

    def __repr__(self):
        return f"<HeartbeatJob {self.name} @ {self.schedule} enabled={self.enabled}>"


class WorkspaceState:
    """
    Snapshot of all loaded workspace files.
    Immutable after creation — replaced atomically on reload.
    """
    def __init__(self):
        self.soul:       str = ""          # SOUL.md full text
        self.agents_raw: str = ""          # AGENTS.md full text
        self.user:       str = ""          # USER.md full text
        self.memory:     str = ""          # MEMORY.md full text
        self.heartbeats: list[HeartbeatJob] = []
        self.mtimes:     dict[str, float]   = {}

    def build_system_prompt_prefix(self) -> str:
        """
        Returns the block injected at the TOP of every LLM system prompt.
        Order: SOUL → USER profile → MEMORY permanent facts
        """
        parts = []

        if self.soul:
            parts.append(self.soul.strip())

        if self.user:
            # Extract only the non-empty meaningful lines
            user_lines = [
                line for line in self.user.splitlines()
                if line.strip()
                and not line.startswith("#")
                and "(" not in line          # skip template placeholders
                and line.strip() != "-"
            ]
            if user_lines:
                parts.append("## User Context\n" + "\n".join(user_lines))

        if self.memory:
            mem_lines = [
                line for line in self.memory.splitlines()
                if line.strip()
                and not line.startswith("#")
                and "never" not in line.lower()
                and "auto-generated" not in line.lower()
            ]
            if mem_lines:
                parts.append("## Permanent Memory\n" + "\n".join(mem_lines))

        return "\n\n".join(parts)

    def get_enabled_heartbeats(self) -> list[HeartbeatJob]:
        return [j for j in self.heartbeats if j.enabled]


# ─────────────────────────────────────────────────────────────────────────────
# Parser for HEARTBEAT.md
# ─────────────────────────────────────────────────────────────────────────────

def _parse_heartbeat_md(text: str) -> list[HeartbeatJob]:
    """
    Parses HEARTBEAT.md into a list of HeartbeatJob objects.

    Expected format per job:
      ### job_name
      - schedule: HH:MM
      - task: do something
      - output: voice
      - enabled: true
    """
    jobs   = []
    blocks = re.split(r"^###\s+", text, flags=re.MULTILINE)

    for block in blocks[1:]:  # skip preamble
        lines      = block.strip().splitlines()
        if not lines:
            continue

        name       = lines[0].strip().lower().replace(" ", "_")
        schedule   = ""
        task       = ""
        output     = "voice"
        enabled    = True

        for line in lines[1:]:
            line = line.strip()
            if not line.startswith("-"):
                continue
            line = line.lstrip("- ").strip()

            if line.lower().startswith("schedule:"):
                schedule = line.split(":", 1)[1].strip()
            elif line.lower().startswith("task:"):
                task = line.split(":", 1)[1].strip()
            elif line.lower().startswith("output:"):
                output = line.split(":", 1)[1].strip().lower()
            elif line.lower().startswith("enabled:"):
                val = line.split(":", 1)[1].strip().lower()
                enabled = val not in ("false", "no", "0")

        if name and schedule and task:
            jobs.append(HeartbeatJob(
                name=name, schedule=schedule, task=task,
                output=output, enabled=enabled
            ))

    return jobs


# ─────────────────────────────────────────────────────────────────────────────
# Workspace loader
# ─────────────────────────────────────────────────────────────────────────────

class WorkspaceLoader:
    """
    Loads all workspace/*.md files and keeps them hot-reloaded.

    Usage:
        ws = WorkspaceLoader()
        ws.start()
        prompt_prefix = ws.state.build_system_prompt_prefix()
        heartbeats    = ws.state.get_enabled_heartbeats()
    """

    FILES = {
        "soul":    "SOUL.md",
        "agents":  "AGENTS.md",
        "user":    "USER.md",
        "memory":  "MEMORY.md",
        "heartbeat": "HEARTBEAT.md",
    }

    def __init__(self, workspace_dir: Path = WORKSPACE_DIR,
                 watch_interval: float = 5.0):
        self._dir             = workspace_dir
        self._interval        = watch_interval
        self._lock            = threading.RLock()
        self._state           = WorkspaceState()
        self._heartbeat_cb:   list[Callable[[list[HeartbeatJob]], None]] = []
        self._stop            = threading.Event()
        self._thread: threading.Thread | None = None

        # Ensure workspace dir exists with defaults
        self._dir.mkdir(parents=True, exist_ok=True)
        self._load_all()

    # ── Public API ────────────────────────────────────────────────────────────

    @property
    def state(self) -> WorkspaceState:
        with self._lock:
            return self._state

    def on_heartbeat_change(self, callback: Callable[[list[HeartbeatJob]], None]):
        """Register a callback fired whenever HEARTBEAT.md changes."""
        self._heartbeat_cb.append(callback)

    def start(self):
        """Start the hot-reload watcher thread."""
        self._thread = threading.Thread(
            target=self._watch_loop,
            daemon=True,
            name="WorkspaceWatcher"
        )
        self._thread.start()
        log.info(f"WorkspaceLoader watching {self._dir} every {self._interval}s")

    def stop(self):
        self._stop.set()

    def reload(self):
        """Force a manual reload of all files."""
        self._load_all()

    # ── Loading ───────────────────────────────────────────────────────────────

    def _load_all(self):
        new_state  = WorkspaceState()
        hb_changed = False

        with self._lock:
            old_hb_mtime = self._state.mtimes.get("HEARTBEAT.md", 0)

        for key, filename in self.FILES.items():
            path  = self._dir / filename
            mtime = path.stat().st_mtime if path.exists() else 0
            new_state.mtimes[filename] = mtime

            if not path.exists():
                continue

            try:
                text = path.read_text(encoding="utf-8")
            except Exception as e:
                log.warning(f"Could not read {filename}: {e}")
                continue

            if key == "soul":
                new_state.soul = text
            elif key == "agents":
                new_state.agents_raw = text
            elif key == "user":
                new_state.user = text
            elif key == "memory":
                new_state.memory = text
            elif key == "heartbeat":
                new_state.heartbeats = _parse_heartbeat_md(text)
                if mtime != old_hb_mtime:
                    hb_changed = True

        with self._lock:
            self._state = new_state

        if hb_changed:
            enabled = new_state.get_enabled_heartbeats()
            log.info(f"HEARTBEAT.md reloaded — {len(enabled)} active jobs")
            for cb in self._heartbeat_cb:
                try:
                    cb(new_state.heartbeats)
                except Exception as e:
                    log.error(f"Heartbeat callback error: {e}")

    def _watch_loop(self):
        while not self._stop.is_set():
            time.sleep(self._interval)
            try:
                # Check if any file changed
                changed = False
                with self._lock:
                    current_mtimes = self._state.mtimes.copy()

                for filename in self.FILES.values():
                    path  = self._dir / filename
                    mtime = path.stat().st_mtime if path.exists() else 0
                    if mtime != current_mtimes.get(filename, 0):
                        changed = True
                        log.info(f"Workspace change detected: {filename}")
                        break

                if changed:
                    self._load_all()

            except Exception as e:
                log.error(f"WorkspaceWatcher error: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# Singleton
# ─────────────────────────────────────────────────────────────────────────────

_loader: WorkspaceLoader | None = None


def get_workspace() -> WorkspaceLoader:
    global _loader
    if _loader is None:
        _loader = WorkspaceLoader()
        _loader.start()
    return _loader
