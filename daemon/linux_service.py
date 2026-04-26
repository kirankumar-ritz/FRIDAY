"""
Friday v8 — Linux systemd Daemon Installer
===========================================
Installs Friday as a systemd user service.
Runs at login, restarts on failure, survives crashes.

User service (no root required):
  ~/.config/systemd/user/friday.service

System service (root required — runs before login):
  /etc/systemd/system/friday.service

Usage:
  python daemon_manager.py install   (user service, recommended)
  python daemon_manager.py install --system  (system service, requires root)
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

FRIDAY_DIR   = Path(__file__).parent.parent
SERVICE_NAME = "friday"
SERVICE_FILE = f"{SERVICE_NAME}.service"


class SystemdDaemon:

    def __init__(self, system_wide: bool = False):
        self._system = system_wide

    def _unit_path(self) -> Path:
        if self._system:
            return Path("/etc/systemd/system") / SERVICE_FILE
        return Path.home() / ".config" / "systemd" / "user" / SERVICE_FILE

    def _systemctl(self, *args) -> subprocess.CompletedProcess:
        cmd = ["systemctl"]
        if not self._system:
            cmd.append("--user")
        cmd.extend(args)
        return subprocess.run(cmd, capture_output=True, text=True)

    def _unit_content(self) -> str:
        python_exe = sys.executable
        main_py    = FRIDAY_DIR / "main.py"
        log_dir    = FRIDAY_DIR / "logs"
        env_file   = FRIDAY_DIR / ".env"

        env_line = f"EnvironmentFile={env_file}" if env_file.exists() else ""

        scope = "default.target" if not self._system else "multi-user.target"

        return f"""[Unit]
Description=Friday AI Assistant v8
After=network.target
StartLimitIntervalSec=60
StartLimitBurst=5

[Service]
Type=simple
WorkingDirectory={FRIDAY_DIR}
ExecStart={python_exe} {main_py}
Restart=on-failure
RestartSec=5s
StandardOutput=append:{log_dir}/friday_daemon.log
StandardError=append:{log_dir}/friday_daemon_err.log
{env_line}

# Resource limits — prevent Friday from overwhelming the system
CPUQuota=40%
MemoryMax=512M

[Install]
WantedBy={scope}
"""

    def install(self) -> bool:
        unit_path = self._unit_path()
        unit_path.parent.mkdir(parents=True, exist_ok=True)

        # Write unit file
        unit_path.write_text(self._unit_content(), encoding="utf-8")
        log.info(f"Unit file written: {unit_path}")

        # Reload daemon
        r = self._systemctl("daemon-reload")
        if r.returncode != 0:
            log.error(f"daemon-reload failed: {r.stderr}")
            return False

        # Enable service
        r = self._systemctl("enable", SERVICE_NAME)
        if r.returncode != 0:
            log.error(f"enable failed: {r.stderr}")
            return False

        log.info(f"systemd service '{SERVICE_NAME}' installed and enabled")
        return True

    def remove(self) -> bool:
        self.stop()
        self._systemctl("disable", SERVICE_NAME)
        unit_path = self._unit_path()
        if unit_path.exists():
            unit_path.unlink()
        self._systemctl("daemon-reload")
        log.info(f"Service '{SERVICE_NAME}' removed")
        return True

    def start(self) -> bool:
        r = self._systemctl("start", SERVICE_NAME)
        return r.returncode == 0

    def stop(self) -> bool:
        r = self._systemctl("stop", SERVICE_NAME)
        return r.returncode == 0

    def restart(self) -> bool:
        r = self._systemctl("restart", SERVICE_NAME)
        return r.returncode == 0

    def status(self) -> str:
        r = self._systemctl("is-active", SERVICE_NAME)
        return r.stdout.strip()  # "active" | "inactive" | "failed" | "unknown"

    def logs(self, lines: int = 50) -> str:
        cmd = ["journalctl"]
        if not self._system:
            cmd.append("--user")
        cmd += ["-u", SERVICE_NAME, "-n", str(lines), "--no-pager"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        return r.stdout

    def is_installed(self) -> bool:
        return self._unit_path().exists()
