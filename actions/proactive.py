"""
Proactive Action — scheduled briefings and smart background alerts.
Runs scheduled tasks: morning briefing, battery monitor, focus reminders.
All schedules are configurable in config.yaml under proactive: section.
No API key needed.
"""

from __future__ import annotations
import threading
import time
import datetime
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)

_scheduler_thread = None
_tts_ref          = None
_stop_event       = threading.Event()


def init_proactive(tts, cfg: dict):
    """Called from engine_loop on startup to start background scheduler."""
    global _tts_ref, _scheduler_thread
    _tts_ref = tts
    pro_cfg  = cfg.get("proactive", {})
    if not pro_cfg.get("enabled", True):
        log.info("Proactive scheduler disabled in config.")
        return

    _scheduler_thread = threading.Thread(
        target=_scheduler_loop, args=(pro_cfg,),
        daemon=True, name="FridayProactive"
    )
    _scheduler_thread.start()
    log.info("Proactive scheduler started.")


def _scheduler_loop(cfg: dict):
    morning_time   = cfg.get("morning_briefing_time", "08:00")
    battery_warn   = cfg.get("battery_warn_percent", 20)
    battery_check  = cfg.get("battery_check_interval_mins", 5)
    last_morning   = None
    last_battery_warn = 0

    while not _stop_event.is_set():
        now  = datetime.datetime.now()
        hhmm = now.strftime("%H:%M")

        # Morning briefing
        if morning_time and hhmm == morning_time:
            today = now.date()
            if last_morning != today:
                last_morning = today
                _speak_morning_briefing()
                time.sleep(61)  # avoid double-fire within the same minute
                continue

        # Battery alert
        if battery_warn > 0:
            elapsed_since_warn = time.time() - last_battery_warn
            if elapsed_since_warn > battery_check * 60:
                try:
                    import psutil
                    batt = psutil.sensors_battery()
                    if batt and not batt.power_plugged and batt.percent <= battery_warn:
                        _say(
                            f"Hey, battery is at {int(batt.percent)}%. "
                            "Plug in when you get a chance."
                        )
                        last_battery_warn = time.time()
                except Exception:
                    pass

        time.sleep(30)


def _speak_morning_briefing():
    try:
        from actions.news import NewsAction
        from actions.web_search import WebSearchAction

        now      = datetime.datetime.now()
        greeting = _time_greeting(now.hour)
        time_str = now.strftime("%I:%M %p").lstrip("0")

        _say(f"{greeting}. It's {time_str}. Let me get your briefing.")
        time.sleep(1.5)

        news = NewsAction().execute("get_news", {})
        if news:
            _say(news)
    except Exception as e:
        log.error(f"Morning briefing error: {e}")
        _say("Good morning. Briefing system hit a snag today.")


def _time_greeting(hour: int) -> str:
    if hour < 12:
        return "Good morning"
    if hour < 17:
        return "Good afternoon"
    return "Good evening"


def _say(text: str):
    if _tts_ref:
        try:
            _tts_ref.speak(text)
        except Exception as e:
            log.error(f"Proactive TTS error: {e}")


class ProactiveAction(ActionModule):
    """Handles manual briefing trigger from voice command."""

    def execute(self, action: str, params: dict) -> str:
        if action == "morning_briefing":
            return self._briefing()
        elif action == "proactive_status":
            return self._status()
        return ""

    def _briefing(self) -> str:
        try:
            from actions.news import NewsAction
            now      = datetime.datetime.now()
            greeting = _time_greeting(now.hour)
            time_str = now.strftime("%I:%M %p").lstrip("0")
            news     = NewsAction().execute("get_news", {})
            return f"{greeting}. It's {time_str}. {news}"
        except Exception as e:
            log.error(f"Briefing error: {e}")
            return "Couldn't get the briefing right now."

    def _status(self) -> str:
        running = _scheduler_thread and _scheduler_thread.is_alive()
        return "Proactive scheduler is running." if running else "Proactive scheduler is off."
