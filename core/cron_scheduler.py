"""
Friday v8 — Heartbeat & Cron Scheduler (OpenClaw-style)
=========================================================
Background agents that run proactively — no user prompt needed.
Replaces the simple proactive.py scheduler with a full cron engine.

Features:
  - Named cron jobs with CRON-style schedule strings
  - Heartbeat daemon that fires every N minutes
  - Jobs can use the full Friday action pipeline
  - Jobs defined in config.yaml under 'cron:' section
  - Friday can create new cron jobs mid-conversation (dynamic)

config.yaml example:
  cron:
    enabled: true
    heartbeat_minutes: 5
    jobs:
      - name: morning_briefing
        schedule: "08:00"          # HH:MM daily
        action: morning_briefing
        params: {}
      - name: battery_check
        schedule: "*/5"            # every 5 minutes
        action: system_battery
        params: {}
      - name: news_digest
        schedule: "12:00"
        action: get_news
        params: {}
"""

from __future__ import annotations

import threading
import time
import datetime
import re
from typing import Callable, Optional
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Job definition
# ─────────────────────────────────────────────────────────────────────────────

class CronJob:
    """
    A scheduled job.
    schedule formats:
      "HH:MM"   — daily at that time
      "*/N"     — every N minutes
      "daily"   — alias for 08:00
    """

    def __init__(self, name: str, schedule: str, action: str,
                 params: dict | None = None, speak: bool = True):
        self.name     = name
        self.schedule = schedule
        self.action   = action
        self.params   = params or {}
        self.speak    = speak
        self._last_run_date: datetime.date | None = None
        self._last_run_ts:   float = 0

    def is_due(self, now: datetime.datetime) -> bool:
        hhmm = now.strftime("%H:%M")

        # Daily at HH:MM
        if re.match(r"^\d{2}:\d{2}$", self.schedule):
            if hhmm == self.schedule:
                if self._last_run_date != now.date():
                    return True
            return False

        # Every N minutes: "*/N"
        m = re.match(r"^\*/(\d+)$", self.schedule)
        if m:
            interval_secs = int(m.group(1)) * 60
            return (time.time() - self._last_run_ts) >= interval_secs

        # "daily" alias
        if self.schedule == "daily":
            if hhmm == "08:00" and self._last_run_date != now.date():
                return True

        return False

    def mark_ran(self, now: datetime.datetime):
        self._last_run_date = now.date()
        self._last_run_ts   = time.time()


# ─────────────────────────────────────────────────────────────────────────────
# Heartbeat daemon
# ─────────────────────────────────────────────────────────────────────────────

class HeartbeatAgent:
    """
    Fires a heartbeat callback every N minutes.
    Used for: memory consolidation, health checks, proactive nudges.
    """

    def __init__(self, interval_minutes: int, callback: Callable):
        self._interval = interval_minutes * 60
        self._callback = callback
        self._stop     = threading.Event()
        self._thread   = threading.Thread(
            target=self._loop, daemon=True, name="FridayHeartbeat"
        )

    def start(self):
        self._thread.start()
        log.info(f"Heartbeat agent started (every {self._interval//60} min)")

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.is_set():
            time.sleep(self._interval)
            try:
                self._callback()
            except Exception as e:
                log.error(f"Heartbeat callback error: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# Cron scheduler
# ─────────────────────────────────────────────────────────────────────────────

class CronScheduler:
    """
    Runs registered CronJobs on schedule.
    Integrates with TTS and executor for fully autonomous action.
    """

    def __init__(self):
        self._jobs:    list[CronJob] = []
        self._tts      = None
        self._executor = None
        self._stop     = threading.Event()
        self._thread:  threading.Thread | None = None
        self._heartbeat: HeartbeatAgent | None = None
        self._lock     = threading.Lock()

    def configure(self, tts, executor, cfg: dict):
        self._tts      = tts
        self._executor = executor

        cron_cfg = cfg.get("cron", {})
        if not cron_cfg.get("enabled", True):
            log.info("Cron scheduler disabled in config.")
            return

        # Load jobs from config
        # NOTE: "jobs:" with no children in YAML returns None, not [] — guard it
        for job_def in (cron_cfg.get("jobs") or []):
            self.add_job(CronJob(
                name     = job_def.get("name", "unnamed"),
                schedule = job_def.get("schedule", "*/60"),
                action   = job_def.get("action", "conversation"),
                params   = job_def.get("params", {}),
                speak    = job_def.get("speak", True),
            ))

        # Default jobs (matching old proactive.py behaviour + more)
        self._add_defaults(cron_cfg)

        # Heartbeat
        hb_mins = cron_cfg.get("heartbeat_minutes", 5)
        self._heartbeat = HeartbeatAgent(hb_mins, self._on_heartbeat)

        log.info(f"CronScheduler configured — {len(self._jobs)} jobs")

    def _add_defaults(self, cron_cfg: dict):
        """
        Load jobs from HEARTBEAT.md (workspace) first.
        Fall back to hardcoded defaults if workspace unavailable.
        """
        existing_names = {j.name for j in self._jobs}

        # Primary: load from HEARTBEAT.md
        for hb_job in self._load_heartbeat_jobs():
            if hb_job.name not in existing_names:
                self._jobs.append(CronJob(
                    name     = hb_job.name,
                    schedule = hb_job.schedule,
                    action   = "heartbeat_task",
                    params   = {"task": hb_job.task, "output": hb_job.output},
                    speak    = hb_job.output == "voice",
                ))
                existing_names.add(hb_job.name)

        # Always keep memory consolidation (internal housekeeping)
        if "memory_consolidate" not in existing_names:
            self._jobs.append(CronJob(
                "memory_consolidate", "*/30", "_memory_consolidate", {}, speak=False
            ))

        # Fallback defaults if HEARTBEAT.md was empty
        fallbacks = [
            ("morning_briefing", cron_cfg.get("morning_briefing_time", "08:00"),
             "morning_briefing", {}, True),
            ("battery_check", "*/5", "system_battery", {}, False),
        ]
        for name_, sched, action, params, speak in fallbacks:
            if name_ not in existing_names:
                self._jobs.append(CronJob(name_, sched, action, params, speak=speak))

    def _load_heartbeat_jobs(self):
        """Load HeartbeatJob list from workspace HEARTBEAT.md."""
        try:
            from core.workspace import get_workspace
            ws = get_workspace()
            # WorkspaceLoader exposes .state; guard against not-yet-loaded state
            state = getattr(ws, "state", None)
            if state is None:
                return []
            jobs = state.get_enabled_heartbeats()
            # Defensive: always return a list even if the method returns None
            return jobs if jobs is not None else []
        except Exception as e:
            log.debug(f"HEARTBEAT.md not available: {e}")
            return []

    def sync_from_heartbeat(self, heartbeat_jobs: list):
        """
        Hot-sync called when HEARTBEAT.md changes on disk.
        Removes stale jobs, adds new/changed ones — zero restart needed.
        """
        hb_names = {j.name for j in heartbeat_jobs}
        with self._lock:
            # Remove jobs sourced from HEARTBEAT.md that are now gone
            self._jobs = [
                j for j in self._jobs
                if j.action != "heartbeat_task" or j.name in hb_names
            ]
            existing = {j.name for j in self._jobs}
            for hb_job in heartbeat_jobs:
                if hb_job.name not in existing:
                    self._jobs.append(CronJob(
                        name     = hb_job.name,
                        schedule = hb_job.schedule,
                        action   = "heartbeat_task",
                        params   = {"task": hb_job.task, "output": hb_job.output},
                        speak    = hb_job.output == "voice",
                    ))
        log.info(f"HEARTBEAT.md hot-sync — {len(self._jobs)} jobs active")

    def add_job(self, job: CronJob):
        with self._lock:
            # Replace existing job with same name
            self._jobs = [j for j in self._jobs if j.name != job.name]
            self._jobs.append(job)
        log.info(f"Cron job added: {job.name} @ {job.schedule}")

    def remove_job(self, name: str) -> bool:
        with self._lock:
            before = len(self._jobs)
            self._jobs = [j for j in self._jobs if j.name != name]
            return len(self._jobs) < before

    def list_jobs(self) -> list[dict]:
        with self._lock:
            return [{"name": j.name, "schedule": j.schedule, "action": j.action}
                    for j in self._jobs]

    def start(self):
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="FridayCron"
        )
        self._thread.start()
        if self._heartbeat:
            self._heartbeat.start()
        log.info("Cron scheduler started")

    def stop(self):
        self._stop.set()
        if self._heartbeat:
            self._heartbeat.stop()

    def _loop(self):
        while not self._stop.is_set():
            now = datetime.datetime.now()
            with self._lock:
                jobs_snapshot = list(self._jobs)

            for job in jobs_snapshot:
                try:
                    if job.is_due(now):
                        job.mark_ran(now)
                        threading.Thread(
                            target=self._run_job,
                            args=(job,),
                            daemon=True,
                            name=f"CronJob:{job.name}",
                        ).start()
                except Exception as e:
                    log.error(f"Cron check error for {job.name}: {e}")

            time.sleep(30)  # check every 30s

    def _run_job(self, job: CronJob):
        """Execute a scheduled job through the existing Friday pipeline."""
        log.info(f"Cron running: {job.name} → {job.action}")

        # Internal housekeeping jobs
        if job.action == "_memory_consolidate":
            self._do_memory_consolidate()
            return

        if self._executor is None:
            return

        try:
            # HEARTBEAT.md tasks: pass plain-English task to LLM
            if job.action == "heartbeat_task":
                spoken = self._run_heartbeat_task(job)
            else:
                intent = {"action": job.action, "params": job.params, "response": ""}
                result = self._executor.run(intent)
                spoken = result.result if result and result.result else ""

            # Battery guard: only alert if actually low
            if job.action == "system_battery" and spoken:
                try:
                    import psutil
                    batt = psutil.sensors_battery()
                    if batt and not batt.power_plugged and batt.percent > 20:
                        return
                except Exception:
                    pass

            if not spoken:
                return

            output = job.params.get("output", "voice") if job.action == "heartbeat_task" else "voice"

            if output == "silent":
                return
            elif output in ("telegram", "discord", "whatsapp"):
                self._send_to_channel(output, spoken)
            elif job.speak and self._tts:
                self._tts.speak(spoken)

        except Exception as e:
            log.error(f"Cron job {job.name} failed: {e}")

    def _run_heartbeat_task(self, job: CronJob) -> str:
        """
        Run a HEARTBEAT.md plain-English task through the LLM pipeline.
        The task description becomes the user message — Friday handles it autonomously.
        """
        try:
            from core.io_router import InputRouter
            # Re-use the global input router if available
            from core import _global_input_router
            if _global_input_router:
                return _global_input_router.route_text(job.params.get("task", ""))
        except Exception:
            pass

        # Fallback: use executor directly for known action words
        task = job.params.get("task", "").lower()
        if "weather" in task:
            r = self._executor.run({"action": "weather_current", "params": {}, "response": ""})
            return r.result or ""
        elif "news" in task:
            r = self._executor.run({"action": "get_news", "params": {}, "response": ""})
            return r.result or ""
        elif "battery" in task:
            r = self._executor.run({"action": "system_battery", "params": {}, "response": ""})
            return r.result or ""
        elif "memory" in task or "consolidat" in task:
            self._do_memory_consolidate()
            return ""
        elif "briefing" in task:
            r = self._executor.run({"action": "morning_briefing", "params": {}, "response": ""})
            return r.result or ""
        return ""

    def _send_to_channel(self, channel: str, text: str):
        """Deliver proactive output to a chat channel instead of voice."""
        try:
            from core.channel_gateway import get_gateway
            gw = get_gateway()
            if gw and channel in gw._adapters:
                adapter = gw._adapters[channel]
                # Broadcast to first known chat_id (stored on first message)
                chat_id = getattr(adapter, "_last_chat_id", None)
                if chat_id:
                    adapter.send(chat_id, text)
        except Exception as e:
            log.warning(f"Channel delivery failed ({channel}): {e}")

    def _do_memory_consolidate(self):
        """Background memory maintenance — no TTS output."""
        try:
            from core.memory_db import _summarise_old_entries
            _summarise_old_entries()
        except Exception as e:
            log.debug(f"Memory consolidation skipped: {e}")

    def _on_heartbeat(self):
        """Heartbeat callback — runs every N minutes. Used for health + nudges."""
        log.debug("Heartbeat pulse")
        # Future: check for proactive nudges, memory triggers, etc.

    # ── Dynamic job creation from conversation ───────────────────────────────

    def create_from_voice(self, name: str, schedule: str, task_description: str) -> str:
        """
        Friday can create new cron jobs mid-conversation.
        e.g. "Remind me to drink water every 30 minutes"
        """
        job = CronJob(
            name     = name.replace(" ", "_").lower(),
            schedule = schedule,
            action   = "conversation",
            params   = {"message": task_description},
            speak    = True,
        )
        self.add_job(job)
        friendly = schedule.replace("*/", "every ") + (" minutes" if "/" in schedule else " daily")
        return f"Done — I'll {task_description} {friendly}."


# ─────────────────────────────────────────────────────────────────────────────
# Singleton + init
# ─────────────────────────────────────────────────────────────────────────────

_scheduler: CronScheduler | None = None


def get_scheduler() -> CronScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = CronScheduler()
    return _scheduler


def init_cron(tts, executor, cfg: dict):
    """Called from engine_loop on startup."""
    sched = get_scheduler()
    sched.configure(tts, executor, cfg)
    sched.start()
    return sched
