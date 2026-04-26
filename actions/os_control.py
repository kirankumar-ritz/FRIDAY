"""
OS Control Action — open apps, run shell commands, system controls.
Windows: volume, brightness, Spotify control, window management.
"""

import subprocess
import platform
import shutil
import os
import re
import sys
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)

OS = platform.system().lower()

APP_MAP = {
    "chrome":    {"darwin": "Google Chrome",  "windows": "chrome",     "linux": "google-chrome"},
    "firefox":   {"darwin": "Firefox",        "windows": "firefox",    "linux": "firefox"},
    "vscode":    {"darwin": "Visual Studio Code","windows": "code",    "linux": "code"},
    "terminal":  {"darwin": "Terminal",       "windows": "cmd",        "linux": "x-terminal-emulator"},
    "spotify":   {"darwin": "Spotify",        "windows": "spotify",    "linux": "spotify"},
    "explorer":  {"darwin": "Finder",         "windows": "explorer",   "linux": "nautilus"},
    "notepad":   {"darwin": "TextEdit",       "windows": "notepad",    "linux": "gedit"},
    "calculator":{"darwin": "Calculator",     "windows": "calc",       "linux": "gnome-calculator"},
    "slack":     {"darwin": "Slack",          "windows": "slack",      "linux": "slack"},
    "zoom":      {"darwin": "zoom.us",        "windows": "zoom",       "linux": "zoom"},
    "teams":     {"darwin": "Microsoft Teams","windows": "teams",      "linux": "teams"},
    "word":      {"darwin": "Microsoft Word", "windows": "winword",    "linux": "libreoffice"},
    "excel":     {"darwin": "Microsoft Excel","windows": "excel",      "linux": "libreoffice"},
    "outlook":   {"darwin": "Microsoft Outlook","windows": "outlook",  "linux": "thunderbird"},
    "discord":   {"darwin": "Discord",        "windows": "discord",    "linux": "discord"},
    "whatsapp":  {"darwin": "WhatsApp",       "windows": "whatsapp",   "linux": "whatsapp"},
    "telegram":  {"darwin": "Telegram",       "windows": "telegram",   "linux": "telegram"},
    "vlc":       {"darwin": "VLC",            "windows": "vlc",        "linux": "vlc"},
    "paint":     {"darwin": "Paintbrush",     "windows": "mspaint",    "linux": "gimp"},
    "taskmanager":{"darwin":"Activity Monitor","windows":"taskmgr",    "linux": "gnome-system-monitor"},
}

BLOCKED_PATTERNS = [
    "rm -rf /", "rm -rf *",
    "format c:", "format /",
    "del /f /s /q c:\\",
    ":(){:|:&};:",
    "shutdown", "reboot", "restart-computer",
    "reg delete", "reg add",
    "cipher /w", "bcdedit", "diskpart",
    "netsh firewall",
]

# Patterns to scrub from shell output before speaking
_SCRUB_PATTERNS = [
    re.compile(r'[A-Za-z]:[\\\/][^\s,;|]+'),     # file paths like C:\Windows\...
    re.compile(r'https?://\S+'),                   # URLs
    re.compile(r'\b\w+\.exe\b', re.I),            # .exe filenames
    re.compile(r'\b\w+\.dll\b', re.I),            # .dll filenames
    re.compile(r'\b\w+\.bat\b', re.I),            # .bat filenames
    re.compile(r'[*_`#\[\]{}|<>]'),               # markdown / shell symbols
    re.compile(r'\s{2,}'),                         # multiple spaces
]

def _scrub_for_speech(text: str, max_chars: int = 200) -> str:
    """Strip technical garbage from shell output before speaking it."""
    for pat in _SCRUB_PATTERNS:
        text = pat.sub(' ', text)
    text = text.strip()
    if len(text) > max_chars:
        text = text[:max_chars].rsplit(' ', 1)[0] + '...'
    return text.strip() or "Done."


class OSControlAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        if action == "open_app":
            return self._open_app(params.get("name", "").lower())
        elif action == "shell_command":
            return self._run_shell(params.get("command", ""))
        elif action == "volume":
            return self._set_volume(params.get("level"), params.get("direction"))
        elif action == "brightness":
            return self._set_brightness(params.get("level"), params.get("direction"))
        elif action == "media_control":
            return self._media_control(params.get("command", ""))
        elif action == "window_control":
            return self._window_control(params.get("command", ""))
        return ""

    # ── App launch ─────────────────────────────────────────────────────
    def _open_app(self, name: str) -> str:
        app_names = APP_MAP.get(name)
        if app_names:
            app = app_names.get(OS, name)
        else:
            app = name
        return self._launch(app, name)

    def _launch(self, app: str, friendly: str = "") -> str:
        label = friendly or app
        try:
            if OS == "darwin":
                subprocess.Popen(["open", "-a", app])
            elif OS == "windows":
                subprocess.Popen(f'start "" "{app}"', shell=True)
            else:
                if shutil.which(app):
                    subprocess.Popen([app])
                else:
                    return f"I couldn't find {label} on this system."
            log.info(f"Launched: {app}")
            return f"Opening {label}."
        except Exception as e:
            log.error(f"Launch failed: {e}")
            return f"Couldn't open {label}."

    # ── Shell command ──────────────────────────────────────────────────
    def _run_shell(self, command: str) -> str:
        cmd_lower = command.lower()
        for blocked in BLOCKED_PATTERNS:
            if blocked in cmd_lower:
                return "I won't run that — it looks dangerous."
        try:
            result = subprocess.run(
                command, shell=True, capture_output=True,
                text=True, timeout=15
            )
            raw_output = (result.stdout + result.stderr).strip()
            if not raw_output:
                return "Done."
            # Scrub paths, .exe names, symbols — only speak the meaningful part
            spoken = _scrub_for_speech(raw_output)
            return spoken
        except subprocess.TimeoutExpired:
            return "Command timed out."
        except Exception as e:
            log.error(f"Shell error: {e}")
            return "Command failed."

    # ── Volume control (Windows) ───────────────────────────────────────
    def _set_volume(self, level=None, direction=None) -> str:
        if OS != "windows":
            return "Volume control is only supported on Windows."
        try:
            from ctypes import cast, POINTER
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
            devices = AudioUtilities.GetSpeakers()
            interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = cast(interface, POINTER(IAudioEndpointVolume))

            if direction == "up":
                curr = volume.GetMasterVolumeLevelScalar()
                volume.SetMasterVolumeLevelScalar(min(1.0, curr + 0.1), None)
                return f"Volume up to {int(min(1.0, curr + 0.1) * 100)}%."
            elif direction == "down":
                curr = volume.GetMasterVolumeLevelScalar()
                volume.SetMasterVolumeLevelScalar(max(0.0, curr - 0.1), None)
                return f"Volume down to {int(max(0.0, curr - 0.1) * 100)}%."
            elif direction == "mute":
                volume.SetMute(1, None)
                return "Muted."
            elif direction == "unmute":
                volume.SetMute(0, None)
                return "Unmuted."
            elif level is not None:
                vol = max(0.0, min(1.0, int(level) / 100))
                volume.SetMasterVolumeLevelScalar(vol, None)
                return f"Volume set to {level}%."
            return "Specify a volume level or direction."
        except ImportError:
            return "Volume control needs pycaw. Run: pip install pycaw comtypes"
        except Exception as e:
            log.error(f"Volume error: {e}")
            return "Couldn't change volume."

    # ── Brightness control (Windows) ───────────────────────────────────
    def _set_brightness(self, level=None, direction=None) -> str:
        if OS != "windows":
            return "Brightness control is Windows-only."
        try:
            import wmi
            c = wmi.WMI(namespace="wmi")
            methods = c.WmiMonitorBrightnessMethods()[0]
            brightness_obj = c.WmiMonitorBrightness()[0]
            curr = brightness_obj.CurrentBrightness

            if direction == "up":
                new = min(100, curr + 10)
            elif direction == "down":
                new = max(0, curr - 10)
            elif level is not None:
                new = max(0, min(100, int(level)))
            else:
                return "Specify brightness level or direction."

            methods.WmiSetBrightness(new, 0)
            return f"Brightness set to {new}%."
        except ImportError:
            return "Brightness control needs wmi. Run: pip install wmi"
        except Exception as e:
            log.error(f"Brightness error: {e}")
            try:
                new = 50 if level is None else int(level)
                subprocess.run(
                    f'powershell (Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,{new})',
                    shell=True, timeout=5
                )
                return f"Brightness set to {new}%."
            except Exception:
                return "Couldn't change brightness."

    # ── Media control ──────────────────────────────────────────────────
    def _media_control(self, command: str) -> str:
        cmd = command.lower().strip()
        if OS == "windows":
            key_map = {
                "play": "0xB3", "pause": "0xB3",
                "play pause": "0xB3", "next": "0xB0",
                "previous": "0xB1", "stop": "0xB2",
            }
            vk = key_map.get(cmd)
            if vk:
                try:
                    subprocess.run(
                        f'powershell -c "(New-Object -com WScript.Shell).SendKeys([char]{vk})"',
                        shell=True, timeout=3
                    )
                    label = {"0xB3": "play/pause", "0xB0": "next track",
                             "0xB1": "previous track", "0xB2": "stop"}.get(vk, cmd)
                    return f"{label.capitalize()}."
                except Exception as e:
                    log.error(f"Media key error: {e}")
                    return "Media control failed."
        return f"Media control not supported on {OS}."

    # ── Window management ──────────────────────────────────────────────
    def _window_control(self, command: str) -> str:
        cmd = command.lower().strip()
        if OS != "windows":
            return "Window management is Windows-only."
        try:
            ps_cmds = {
                "minimize all": "(New-Object -com Shell.Application).MinimizeAll()",
                "show desktop": "(New-Object -com Shell.Application).MinimizeAll()",
            }
            ps = ps_cmds.get(cmd)
            if ps:
                subprocess.run(f'powershell -c "{ps}"', shell=True, timeout=5)
                return "Done."
            return f"Window command not recognised."
        except Exception as e:
            log.error(f"Window control error: {e}")
            return "Window control failed."
