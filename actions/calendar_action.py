"""
Calendar Action — example extension module showing how to add new actions.

To activate:
1. Add to router.py _modules dict:
     "calendar_add":   CalendarAction(),
     "calendar_list":  CalendarAction(),
2. Add to the LLM system prompt in llm.py:
     - calendar_add:  { "title": "...", "date": "YYYY-MM-DD", "time": "HH:MM" }
     - calendar_list: { "date": "YYYY-MM-DD" }

macOS uses `osascript` to talk to Calendar.app.
Linux/Windows: swap in your preferred calendar API (Google Calendar, etc.)
"""

import subprocess
import platform
from datetime import datetime
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)
OS = platform.system()


class CalendarAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        if action == "calendar_add":
            return self._add_event(
                title=params.get("title", "New Event"),
                date=params.get("date", ""),
                time=params.get("time", "09:00"),
            )
        elif action == "calendar_list":
            return self._list_events(date=params.get("date", ""))
        return ""

    def _add_event(self, title: str, date: str, time: str) -> str:
        if OS == "Darwin":
            # AppleScript to add event to Calendar.app
            script = f'''
            tell application "Calendar"
              tell calendar "Home"
                make new event with properties {{
                  summary: "{title}",
                  start date: date "{date} {time}:00",
                  end date: date "{date} {time}:00"
                }}
              end tell
            end tell
            '''
            try:
                subprocess.run(["osascript", "-e", script], check=True, capture_output=True)
                return f"Added '{title}' to your calendar on {date} at {time}."
            except subprocess.CalledProcessError as e:
                log.error(f"Calendar AppleScript failed: {e.stderr}")
                return "Couldn't add the calendar event."
        else:
            # Stub for Linux/Windows — integrate Google Calendar API here
            log.info(f"Calendar stub: would add '{title}' on {date} at {time}")
            return f"Calendar integration not configured on this OS. Event noted: {title} on {date}."

    def _list_events(self, date: str) -> str:
        if not date:
            date = datetime.now().strftime("%Y-%m-%d")

        if OS == "Darwin":
            script = f'''
            tell application "Calendar"
              set evts to every event of every calendar whose start date ≥ date "{date} 00:00:00"
              set titles to {{}}
              repeat with e in evts
                set end of titles to summary of e
              end repeat
              return titles
            end tell
            '''
            try:
                result = subprocess.run(
                    ["osascript", "-e", script], capture_output=True, text=True, timeout=5
                )
                events = result.stdout.strip()
                if events:
                    return f"Events on {date}: {events}."
                return f"No events found on {date}."
            except Exception as e:
                log.error(f"Calendar list failed: {e}")
                return "Couldn't read calendar events."
        else:
            return f"Calendar listing not configured on this OS."
