"""
Proactive Alerts — timers and reminders that Nova speaks without being asked.
Runs in its own thread, posts to TTS when time fires.
"""

import threading
import time
from datetime import datetime, timedelta
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)

# Global TTS reference set by engine_loop on startup
_tts_ref  = None
_ui_ref   = None
_timers   = {}   # name → threading.Timer


def init_alerts(tts, ui=None):
    """Called from engine_loop to give alerts access to TTS."""
    global _tts_ref, _ui_ref
    _tts_ref = tts
    _ui_ref  = ui
    log.info("Alert system initialised.")


def _speak_alert(message: str):
    """Speak an alert proactively."""
    if _tts_ref:
        try:
            if _ui_ref:
                try: _ui_ref.post("state", "speaking")
                except Exception: pass
            _tts_ref.speak(message)
            if _ui_ref:
                try: _ui_ref.post("state", "idle")
                except Exception: pass
        except Exception as e:
            log.error(f"Alert TTS error: {e}")


class AlertAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        if action == "set_timer":
            return self._set_timer(
                params.get("duration_seconds", 0),
                params.get("label", "Timer")
            )
        elif action == "set_reminder":
            return self._set_reminder(
                params.get("message", ""),
                params.get("delay_minutes", 5)
            )
        elif action == "cancel_timer":
            return self._cancel(params.get("label", ""))
        return ""

    def _set_timer(self, seconds: int, label: str = "Timer") -> str:
        try:
            seconds = int(seconds)
            if seconds <= 0:
                return "Timer duration must be positive."
            if seconds > 86400:
                return "I can't set timers longer than 24 hours."

            def _fire():
                _speak_alert(f"{label} done.")
                _timers.pop(label, None)

            if label in _timers:
                _timers[label].cancel()

            t = threading.Timer(seconds, _fire)
            t.daemon = True
            t.start()
            _timers[label] = t

            # Human-readable duration
            if seconds < 60:
                dur = f"{seconds} second{'s' if seconds != 1 else ''}"
            elif seconds < 3600:
                mins = seconds // 60
                dur  = f"{mins} minute{'s' if mins != 1 else ''}"
            else:
                hrs = seconds // 3600
                dur = f"{hrs} hour{'s' if hrs != 1 else ''}"

            log.info(f"Timer set: {label} for {dur}")
            return f"Timer set for {dur}."

        except Exception as e:
            log.error(f"Timer error: {e}")
            return "Couldn't set the timer."

    def _set_reminder(self, message: str, delay_minutes: int) -> str:
        if not message:
            return "What should I remind you about?"
        try:
            delay_secs = int(delay_minutes) * 60

            def _fire():
                _speak_alert(f"Reminder: {message}")

            t = threading.Timer(delay_secs, _fire)
            t.daemon = True
            t.start()
            label = f"reminder_{int(time.time())}"
            _timers[label] = t

            log.info(f"Reminder set in {delay_minutes}min: {message}")
            return f"I'll remind you about {message} in {delay_minutes} minutes."
        except Exception as e:
            log.error(f"Reminder error: {e}")
            return "Couldn't set the reminder."

    def _cancel(self, label: str) -> str:
        if label in _timers:
            _timers[label].cancel()
            _timers.pop(label)
            return f"Cancelled {label}."
        if _timers:
            # Cancel all
            for t in _timers.values():
                t.cancel()
            _timers.clear()
            return "All timers cancelled."
        return "No active timers."
