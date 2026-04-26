from __future__ import annotations

from typing import List, Optional
"""
Workflow Engine — executes multi-step task sequences.

Handles: "Prepare my daily workflow setup", "Open Chrome and search X",
"Summarize emails and save to file" type compound requests.

The LLM can return a workflow (list of steps) instead of a single action.
"""

import time
from utils.logger import get_logger

log = get_logger(__name__)


BUILTIN_WORKFLOWS = {
    "daily_setup": [
        {"action": "open_app",      "params": {"name": "chrome"},  "response": "Opening Chrome.", "critical": True},
        {"action": "open_app",      "params": {"name": "vscode"},  "response": "Opening VS Code."},
        {"action": "email_read",    "params": {"count": 3},        "response": "Checking emails."},
        {"action": "web_search",    "params": {"query": "news today"}, "response": "Getting news."},
    ],
    "work_mode": [
        {"action": "open_app",      "params": {"name": "vscode"},  "response": "Opening VS Code.", "critical": True},
        {"action": "open_app",      "params": {"name": "slack"},   "response": "Opening Slack."},
        {"action": "window_control","params": {"command": "minimize all"}, "response": ""},
    ],
    "shutdown_prep": [
        {"action": "email_read",    "params": {"count": 5},        "response": "Final email check."},
        {"action": "screenshot",    "params": {"path": ""},        "response": "Saving screenshot."},
    ],
}


class WorkflowEngine:
    def __init__(self, executor):
        self._executor = executor

    def run_named(self, name: str, tts=None) -> str:
        """Run a built-in named workflow."""
        steps = BUILTIN_WORKFLOWS.get(name.lower().replace(" ", "_"))
        if not steps:
            return f"No workflow named '{name}' found."

        log.info(f"Running workflow: {name} ({len(steps)} steps)")
        if tts:
            tts.speak(f"Starting {name} workflow.")

        results = self._executor.run_workflow(steps)
        passed  = sum(1 for r in results if r.success)
        total   = len(results)

        summary = f"Done. {passed} of {total} steps completed."
        log.info(f"Workflow '{name}': {summary}")
        return summary

    def run_steps(self, steps: List[dict], tts=None) -> str:
        """Run an ad-hoc list of steps (from LLM)."""
        if not steps:
            return "No steps to execute."

        log.info(f"Running ad-hoc workflow: {len(steps)} steps")
        results = self._executor.run_workflow(steps)
        passed  = sum(1 for r in results if r.success)

        if tts and len(steps) > 2:
            tts.speak(f"All done. {passed} of {len(steps)} steps completed.")

        # Return the last meaningful result
        for r in reversed(results):
            if r.result and r.result != "Done.":
                return r.result
        return f"Done. {passed} of {len(steps)} steps completed."

    def is_workflow_request(self, text: str) -> Optional[str]:
        """
        Check if text matches a named workflow.
        Returns workflow name or None.
        """
        text_lower = text.lower()
        checks = {
            "daily_setup":   ["daily setup", "start my day", "morning setup", "daily workflow"],
            "work_mode":     ["work mode", "start work", "focus mode", "coding setup"],
            "shutdown_prep": ["end of day", "shutting down", "wrap up", "finish work"],
        }
        for name, triggers in checks.items():
            if any(t in text_lower for t in triggers):
                return name
        return None
