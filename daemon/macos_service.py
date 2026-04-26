"""
Friday v8 — macOS launchd Daemon Installer
===========================================
Installs Friday as a launchd LaunchAgent.
Runs at login, restarts on crash, keeps alive 24/7.

LaunchAgent (user session, recommended):
  ~/Library/LaunchAgents/com.friday.ai.plist

LaunchDaemon (system-wide, requires root):
  /Library/LaunchDaemons/com.friday.ai.plist

Usage:
  python daemon_manager.py install
  python daemon_manager.py remove
  python daemon_manager.py start
  python daemon_manager.py stop
  python daemon_manager.py status
  python daemon_manager.py logs
"""

from __future__ import annotations

import os
import sys
import subprocess
from pathlib import Path
from utils.logger import get_logger

log = get_logger(__name__)

FRIDAY_DIR  = Path(__file__).parent.parent
BUNDLE_ID   = "com.friday.ai"
PLIST_FILE  = f"{BUNDLE_ID}.plist"


class LaunchdDaemon:

    def __init__(self, system_wide: bool = False):
        self._system = system_wide

    def _plist_path(self) -> Path:
        if self._system:
            return Path("/Library/LaunchDaemons") / PLIST_FILE
        return Path.home() / "Library" / "LaunchAgents" / PLIST_FILE

    def _plist_content(self) -> str:
        python_exe = sys.executable
        main_py    = str(FRIDAY_DIR / "main.py")
        log_dir    = FRIDAY_DIR / "logs"
        log_dir.mkdir(exist_ok=True)

        env_lines = self._build_env_entries()

        return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{BUNDLE_ID}</string>

    <key>ProgramArguments</key>
    <array>
        <string>{python_exe}</string>
        <string>{main_py}</string>
    </array>

    <key>WorkingDirectory</key>
    <string>{FRIDAY_DIR}</string>

    <!-- Keep alive — restart on crash -->
    <key>KeepAlive</key>
    <true/>

    <!-- Run at login -->
    <key>RunAtLoad</key>
    <true/>

    <!-- Throttle rapid restart loops -->
    <key>ThrottleInterval</key>
    <integer>5</integer>

    <!-- Log output -->
    <key>StandardOutPath</key>
    <string>{log_dir}/friday_daemon.log</string>
    <key>StandardErrorPath</key>
    <string>{log_dir}/friday_daemon_err.log</string>

    <!-- Environment variables from .env -->
    <key>EnvironmentVariables</key>
    <dict>
{env_lines}
    </dict>
</dict>
</plist>
"""

    def _build_env_entries(self) -> str:
        """Read .env file and embed key-value pairs into the plist."""
        env_file = FRIDAY_DIR / ".env"
        if not env_file.exists():
            return "        <key>PATH</key><string>/usr/local/bin:/usr/bin:/bin</string>"

        lines = []
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if not raw or raw.startswith("#") or "=" not in raw:
                continue
            key, _, val = raw.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and val:
                lines.append(f"        <key>{key}</key>")
                lines.append(f"        <string>{val}</string>")

        # Always include PATH
        lines.insert(0, "        <key>PATH</key>")
        lines.insert(1, "        <string>/usr/local/bin:/usr/bin:/bin:/opt/homebrew/bin</string>")

        return "\n".join(lines)

    def install(self) -> bool:
        plist_path = self._plist_path()
        plist_path.parent.mkdir(parents=True, exist_ok=True)
        plist_path.write_text(self._plist_content(), encoding="utf-8")
        log.info(f"plist written: {plist_path}")

        # Load immediately
        r = subprocess.run(
            ["launchctl", "load", "-w", str(plist_path)],
            capture_output=True, text=True
        )
        if r.returncode != 0:
            log.error(f"launchctl load failed: {r.stderr}")
            return False

        log.info(f"launchd agent '{BUNDLE_ID}' installed and loaded")
        return True

    def remove(self) -> bool:
        plist_path = self._plist_path()
        if plist_path.exists():
            subprocess.run(
                ["launchctl", "unload", "-w", str(plist_path)],
                capture_output=True, text=True
            )
            plist_path.unlink()
        log.info(f"launchd agent '{BUNDLE_ID}' removed")
        return True

    def start(self) -> bool:
        r = subprocess.run(
            ["launchctl", "start", BUNDLE_ID],
            capture_output=True, text=True
        )
        return r.returncode == 0

    def stop(self) -> bool:
        r = subprocess.run(
            ["launchctl", "stop", BUNDLE_ID],
            capture_output=True, text=True
        )
        return r.returncode == 0

    def status(self) -> str:
        r = subprocess.run(
            ["launchctl", "list", BUNDLE_ID],
            capture_output=True, text=True
        )
        if r.returncode != 0:
            return "not_installed"
        # Parse PID from output
        for line in r.stdout.splitlines():
            if "PID" in line or line.strip().split()[0].isdigit():
                pid = line.strip().split()[0]
                if pid != "-":
                    return f"running (PID {pid})"
        return "stopped"

    def logs(self, lines: int = 50) -> str:
        log_file = FRIDAY_DIR / "logs" / "friday_daemon.log"
        if not log_file.exists():
            return "No log file found."
        all_lines = log_file.read_text(encoding="utf-8").splitlines()
        return "\n".join(all_lines[-lines:])

    def is_installed(self) -> bool:
        return self._plist_path().exists()
