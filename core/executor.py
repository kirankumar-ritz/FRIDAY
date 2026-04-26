"""
Execution Engine v8 — adds skill_* and cron_* action dispatch.
All 16 original action modules unchanged.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from utils.logger import get_logger

log = get_logger(__name__)


@dataclass
class ExecutionResult:
    action:  str
    result:  str = ""
    success: bool = True
    error:   str = ""


class ExecutionEngine:
    def __init__(self, router):
        self._router = router

        # v8: skills action handler
        try:
            from core.skills_engine import get_skills_engine, SkillAction
            self._skill_action = SkillAction(get_skills_engine())
        except Exception as e:
            log.warning(f"SkillAction unavailable: {e}")
            self._skill_action = None

    def run(self, intent: dict) -> ExecutionResult:
        action = intent.get("action", "conversation")
        params = intent.get("params", {})

        # v8: skill actions
        if action.startswith("skill_") and self._skill_action:
            try:
                result = self._skill_action.execute(action, params)
                return ExecutionResult(action=action, result=result)
            except Exception as e:
                log.error(f"Skill action error: {e}")
                return ExecutionResult(action=action, result="Skill error.", success=False)

        # v8: cron actions
        if action.startswith("cron_"):
            return self._handle_cron(action, params)

        # v8: memory_recall / memory_stats (new in v8)
        if action in ("memory_recall", "memory_stats"):
            try:
                from actions.memory import MemoryAction
                result = MemoryAction().execute(action, params)
                return ExecutionResult(action=action, result=result)
            except Exception as e:
                return ExecutionResult(action=action, result="Memory error.", success=False)

        # Original pipeline (all 16 modules)
        try:
            spoken = self._router.dispatch(intent)
            return ExecutionResult(action=action, result=spoken)
        except Exception as e:
            log.error(f"Executor error on '{action}': {e}", exc_info=True)
            return ExecutionResult(action=action, result="Something went wrong.", success=False, error=str(e))

    def _handle_cron(self, action: str, params: dict) -> ExecutionResult:
        try:
            from core.cron_scheduler import get_scheduler
            sched = get_scheduler()

            if action == "cron_list":
                jobs = sched.list_jobs()
                if not jobs:
                    return ExecutionResult(action=action, result="No scheduled jobs yet.")
                names = ", ".join(j["name"] for j in jobs)
                return ExecutionResult(action=action, result=f"Scheduled jobs: {names}.")

            elif action == "cron_add":
                name     = params.get("name", "custom_job")
                schedule = params.get("schedule", "*/60")
                task     = params.get("task", "")
                result   = sched.create_from_voice(name, schedule, task)
                return ExecutionResult(action=action, result=result)

            elif action == "cron_remove":
                name = params.get("name", "")
                ok   = sched.remove_job(name)
                msg  = f"Removed job '{name}'." if ok else f"No job named '{name}'."
                return ExecutionResult(action=action, result=msg)

        except Exception as e:
            log.error(f"Cron action error: {e}")
            return ExecutionResult(action=action, result="Cron error.", success=False)

        return ExecutionResult(action=action, result="Unknown cron action.")
