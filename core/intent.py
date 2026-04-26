from __future__ import annotations

from typing import Optional
"""
Intent Classifier — hybrid rule + LLM system.

FAST PATH (no LLM, <5ms):
  Regex + keyword matching for deterministic commands.
  Used for: volume, media, open app, timer, clipboard — anything unambiguous.

SMART PATH (LLM, ~800ms):
  Only invoked when fast-path cannot confidently classify.
  Used for: complex requests, multi-step, ambiguous phrasing.

This is the critical architectural fix: LLM is a last resort, not first call.
"""

import re
from utils.logger import get_logger

log = get_logger(__name__)

# ── Fast-path rule table ────────────────────────────────────────────────────
# Each rule: (regex_pattern, action, param_extractor_fn)
# param_extractor receives the regex match object → returns params dict

def _vol_level(m):
    return {"level": int(m.group(1))}

def _vol_dir(direction):
    return lambda m: {"direction": direction}

def _media(cmd):
    return lambda m: {"command": cmd}

def _app(m):
    return {"name": (m.group(1) or m.group(0).split()[-1]).lower().strip()}

def _timer_secs(m):
    val, unit = int(m.group(1)), (m.group(2) or "minute").lower()
    secs = val * (1 if "sec" in unit else 60 if "min" in unit else 3600)
    return {"duration_seconds": secs, "label": "Timer"}

def _search(m):
    return {"query": m.group(1).strip()}

def _brightness(direction):
    return lambda m: {"direction": direction}

def _brightness_level(m):
    return {"level": int(m.group(1))}

def _reminder(m):
    msg  = m.group(1).strip()
    mins = int(m.group(2)) if m.group(2) else 5
    return {"message": msg, "delay_minutes": mins}

FAST_RULES = [
    # Volume
    (r"(?:set\s+)?volume\s+(?:to\s+)?(\d+)(?:\s*%)?", "volume", _vol_level),
    (r"(?:turn\s+(?:the\s+)?)?(?:volume|it|sound)\s+(?:all\s+the\s+way\s+)?up|louder|increase\s+volume", "volume", _vol_dir("up")),
    (r"(?:turn\s+(?:the\s+)?)?(?:volume|it|sound)\s+(?:all\s+the\s+way\s+)?down|quieter|lower\s+volume|decrease\s+volume", "volume", _vol_dir("down")),
    (r"\bmute\b(?!\s+(?:un|off))", "volume", _vol_dir("mute")),
    (r"unmute|un-?mute", "volume", _vol_dir("unmute")),

    # Brightness
    (r"brightness\s+(?:to\s+)?(\d+)(?:\s*%)?", "brightness", _brightness_level),
    (r"(?:turn\s+)?brightness\s+up|brighter|increase\s+brightness", "brightness", _brightness("up")),
    (r"(?:turn\s+)?brightness\s+down|dimmer|decrease\s+brightness", "brightness", _brightness("down")),

    # Media
    (r"play\s+(.+?)\s+on\s+spotify", "spotify_play", lambda m: {"query": m.group(1).strip()}),
    (r"play\s+(.+?)\s+on\s+youtube", "youtube_play", lambda m: {"query": m.group(1).strip()}),
    (r"spotify\s+(?:play|start)\s+(.+)", "spotify_play", lambda m: {"query": m.group(1).strip()}),
    (r"\b(?:play|resume)\b(?!\s+\w+\s+(?:song|track|music|on))", "media_control", _media("play")),
    (r"\bpause\b", "media_control", _media("pause")),
    (r"\b(?:next|skip)(?:\s+(?:song|track))?\b", "media_control", _media("next")),
    (r"\b(?:previous|prev|back)(?:\s+(?:song|track))?\b", "media_control", _media("previous")),
    (r"\bstop(?:\s+(?:music|playing))?\b", "media_control", _media("stop")),

    # Timers
    (r"(?:set\s+(?:a\s+)?)?timer\s+(?:for\s+)?(\d+)\s*(second|minute|hour|sec|min|hr)s?", "set_timer", _timer_secs),
    (r"(\d+)\s*(second|minute|hour|sec|min|hr)s?\s+timer", "set_timer", _timer_secs),

    # Web search (explicit)
    (r"(?:search\s+(?:for|the\s+web\s+for)|google|look\s+up)\s+(.+)", "web_search", _search),
    (r"(?:what(?:'s|\s+is)\s+the\s+(?:weather|temperature|forecast))(?!\s+in|\s+at|\s+for)", "web_search", lambda m: {"query": "weather today"}),
    (r"what\s+time\s+is\s+it", "shell_command", lambda m: {"command": "time /t"}),
    (r"what(?:'s|\s+is)\s+(?:today's\s+)?(?:the\s+)?date", "shell_command", lambda m: {"command": "date /t"}),

    # Screenshot
    (r"take\s+(?:a\s+)?screenshot", "screenshot", lambda m: {"path": ""}),

    # Screen read
    (r"what\s+(?:app|window|program)\s+(?:is\s+)?(?:open|active|am\s+i\s+(?:on|in|using))", "screen_read", lambda m: {"mode": "window"}),
    (r"what\s+am\s+i\s+working\s+on", "screen_read", lambda m: {"mode": "window"}),

    # Clipboard
    (r"(?:read|what(?:'s|\s+is)\s+(?:on|in))\s+(?:my\s+)?clipboard", "clipboard_read", lambda m: {}),
    (r"clear\s+(?:my\s+)?clipboard", "clipboard_clear", lambda m: {}),

    # Open apps — explicit "open X"
    (r"open\s+(chrome|firefox|vscode|code|spotify|notepad|calculator|terminal|cmd|slack|zoom|teams|discord|whatsapp|vlc|explorer|outlook|word|excel|paint|taskmanager)", "open_app", _app),

    # Show desktop
    (r"(?:show\s+(?:the\s+)?desktop|minimize\s+all)", "window_control", lambda m: {"command": "minimize all"}),

    # Cancel timer
    (r"cancel\s+(?:all\s+)?(?:the\s+)?timer", "cancel_timer", lambda m: {"label": ""}),

    # Vision — describe screen
    (r"(?:what(?:'s|\s+is)\s+on\s+(?:my\s+)?screen|describe\s+(?:my\s+)?screen|what\s+am\s+i\s+looking\s+at|what\s+do\s+you\s+see)", "vision_describe", lambda m: {"focus": ""}),

    # Spotify — explicit
    (r"(?:what(?:'s|\s+is)\s+(?:playing|this\s+song)|what\s+song\s+is\s+this)", "spotify_current", lambda m: {}),
    (r"spotify\s+volume\s+(\d+)", "spotify_volume", lambda m: {"level": int(m.group(1))}),
    (r"(?:skip|next)\s+(?:song|track)", "spotify_next", lambda m: {}),
    (r"previous\s+(?:song|track)", "spotify_previous", lambda m: {}),

    # YouTube
    (r"youtube\s+(.+)", "youtube_play", lambda m: {"query": m.group(1).strip()}),
    (r"stop\s+(?:youtube|video)", "youtube_stop", lambda m: {}),

    # System health
    (r"(?:how(?:'s|\s+is)\s+(?:my\s+)?(?:cpu|processor)|cpu\s+usage)", "system_cpu", lambda m: {}),
    (r"(?:how(?:'s|\s+is)\s+(?:my\s+)?(?:ram|memory)|memory\s+usage|what(?:'s|\s+is)\s+eating\s+my\s+(?:ram|memory))", "system_ram", lambda m: {}),
    (r"(?:how(?:'s|\s+is)\s+(?:my\s+)?(?:battery|charge)|battery\s+(?:level|status))", "system_battery", lambda m: {}),
    (r"(?:system\s+status|how(?:'s|\s+is)\s+(?:my\s+)?(?:pc|computer|system))", "system_status", lambda m: {}),
    (r"(?:what(?:'s|\s+is)\s+(?:eating|using)\s+(?:my\s+)?(?:cpu|ram|memory|resources)|top\s+processes)", "system_processes", lambda m: {"count": 5}),
    (r"kill\s+(?:process\s+)?(.+)", "system_kill", lambda m: {"name": m.group(1).strip()}),
    (r"how\s+much\s+(?:disk|storage|space)", "system_disk", lambda m: {}),

    # Weather — rich (bypasses web_search fallback)
    (r"(?:what(?:'s|\s+is)\s+the\s+weather\s+(?:in|at|for)\s+)(.+)", "weather_current", lambda m: {"city": m.group(1).strip()}),
    (r"(?:weather\s+in\s+|forecast\s+(?:for\s+|in\s+))(.+)", "weather_current", lambda m: {"city": m.group(1).strip()}),
    (r"(?:forecast|tomorrow(?:'s|\s+)weather)", "weather_forecast", lambda m: {"city": ""}),

    # Morning briefing
    (r"(?:morning\s+briefing|give\s+me\s+(?:a\s+)?briefing|daily\s+update)", "morning_briefing", lambda m: {}),
]

# Compile patterns once at import
_COMPILED = [
    (re.compile(pattern, re.IGNORECASE), action, extractor)
    for pattern, action, extractor in FAST_RULES
]


def classify(text: str) -> Optional[dict]:
    """
    Try fast-path classification.
    Returns intent dict on match, None if LLM is needed.
    """
    text_clean = text.strip().lower()

    for pattern, action, extractor in _COMPILED:
        m = pattern.search(text_clean)
        if m:
            try:
                params = extractor(m)
                log.debug(f"Fast-path: '{text[:60]}' → {action} {params}")
                return {
                    "action": action,
                    "params": params,
                    "response": "",          # router/action fills this
                    "_fast_path": True,
                }
            except Exception as e:
                log.debug(f"Fast-path extractor error: {e}")
                continue

    log.debug(f"Fast-path miss — routing to LLM: '{text[:60]}'")
    return None


def needs_llm(text: str) -> bool:
    """Quick check — is LLM definitely needed?"""
    return classify(text) is None
