"""
Friday v8 — Windows Daemon Installer
=====================================
Two options for Windows always-on operation:

Option A: Task Scheduler (built-in, no extra software)
  - Runs at user login
  - Restarts on failure
  - No admin rights needed for basic setup

Option B: NSSM (Non-Sucking Service Manager)
  - Runs as a true Windows Service
  - Starts before login, survives logouts
  - Requires admin rights
  - Install NSSM from nssm.cc first

Usage:
  python daemon_manager.py install   (auto-picks best option)
  python daemon_manager.py remove
  python daemon_manager.py status
  python daemon_manager.py start
  python daemon_manager.py stop
"""

from __future__ import annotations

import os
import sys
import subprocess
import shutil
from pathlib import Path
from utils.logger import get_logger

log = get_logger(__name__)

FRIDAY_DIR   = Path(__file__).parent.parent
SERVICE_NAME = "FridayAI"
DISPLAY_NAME = "Friday AI Assistant"
DESCRIPTION  = "Friday v8 — Always-on AI assistant daemon"


# ─────────────────────────────────────────────────────────────────────────────
# Task Scheduler (Option A — recommended, no admin needed)
# ─────────────────────────────────────────────────────────────────────────────

class TaskSchedulerDaemon:
    """Windows Task Scheduler based daemon."""

    TASK_NAME = "FridayAI_Daemon"

    def install(self) -> bool:
        python_exe = sys.executable
        main_py    = FRIDAY_DIR / "main.py"
        log_dir    = FRIDAY_DIR / "logs"
        log_dir.mkdir(exist_ok=True)

        # Build XML task definition
        xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{DESCRIPTION}</Description>
    <URI>\\{self.TASK_NAME}</URI>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
    <Enabled>true</Enabled>
  </Settings>
  <Actions>
    <Exec>
      <Command>{python_exe}</Command>
      <Arguments>"{main_py}"</Arguments>
      <WorkingDirectory>{FRIDAY_DIR}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>"""

        xml_path = FRIDAY_DIR / "daemon" / "friday_task.xml"
        xml_path.write_text(xml, encoding="utf-16")

        result = subprocess.run(
            ["schtasks", "/Create", "/TN", self.TASK_NAME,
             "/XML", str(xml_path), "/F"],
            capture_output=True, text=True
        )

        if result.returncode == 0:
            log.info(f"Task Scheduler: '{self.TASK_NAME}' installed")
            return True
        else:
            log.error(f"Task Scheduler install failed: {result.stderr}")
            return False

    def remove(self) -> bool:
        result = subprocess.run(
            ["schtasks", "/Delete", "/TN", self.TASK_NAME, "/F"],
            capture_output=True, text=True
        )
        return result.returncode == 0

    def start(self) -> bool:
        result = subprocess.run(
            ["schtasks", "/Run", "/TN", self.TASK_NAME],
            capture_output=True, text=True
        )
        return result.returncode == 0

    def stop(self) -> bool:
        result = subprocess.run(
            ["schtasks", "/End", "/TN", self.TASK_NAME],
            capture_output=True, text=True
        )
        return result.returncode == 0

    def status(self) -> str:
        result = subprocess.run(
            ["schtasks", "/Query", "/TN", self.TASK_NAME, "/FO", "LIST"],
            capture_output=True, text=True
        )
        if result.returncode != 0:
            return "not_installed"
        output = result.stdout.lower()
        if "running" in output:
            return "running"
        if "ready" in output:
            return "ready"
        return "unknown"

    def is_installed(self) -> bool:
        result = subprocess.run(
            ["schtasks", "/Query", "/TN", self.TASK_NAME],
            capture_output=True, text=True
        )
        return result.returncode == 0


# ─────────────────────────────────────────────────────────────────────────────
# NSSM Service (Option B — true Windows Service, requires admin)
# ─────────────────────────────────────────────────────────────────────────────

class NSSMDaemon:
    """NSSM-based Windows Service daemon."""

    def _nssm(self) -> str | None:
        return shutil.which("nssm")

    def is_available(self) -> bool:
        return self._nssm() is not None

    def install(self) -> bool:
        nssm = self._nssm()
        if not nssm:
            log.error("NSSM not found. Download from nssm.cc and add to PATH")
            return False

        python_exe = sys.executable
        main_py    = str(FRIDAY_DIR / "main.py")

        cmds = [
            [nssm, "install",    SERVICE_NAME, python_exe, f'"{main_py}"'],
            [nssm, "set", SERVICE_NAME, "AppDirectory",   str(FRIDAY_DIR)],
            [nssm, "set", SERVICE_NAME, "DisplayName",    DISPLAY_NAME],
            [nssm, "set", SERVICE_NAME, "Description",    DESCRIPTION],
            [nssm, "set", SERVICE_NAME, "AppStdout",      str(FRIDAY_DIR / "logs" / "nssm_stdout.log")],
            [nssm, "set", SERVICE_NAME, "AppStderr",      str(FRIDAY_DIR / "logs" / "nssm_stderr.log")],
            [nssm, "set", SERVICE_NAME, "AppRestartDelay", "5000"],
            [nssm, "set", SERVICE_NAME, "Start",           "SERVICE_AUTO_START"],
        ]

        for cmd in cmds:
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode not in (0, 1):  # 1 = already set
                log.error(f"NSSM command failed: {' '.join(cmd)}\n{r.stderr}")
                return False

        log.info(f"NSSM service '{SERVICE_NAME}' installed")
        return True

    def remove(self) -> bool:
        nssm = self._nssm()
        if not nssm:
            return False
        self.stop()
        r = subprocess.run([nssm, "remove", SERVICE_NAME, "confirm"],
                           capture_output=True, text=True)
        return r.returncode == 0

    def start(self) -> bool:
        nssm = self._nssm()
        if not nssm:
            return False
        r = subprocess.run([nssm, "start", SERVICE_NAME],
                           capture_output=True, text=True)
        return r.returncode == 0

    def stop(self) -> bool:
        nssm = self._nssm()
        if not nssm:
            return False
        r = subprocess.run([nssm, "stop", SERVICE_NAME],
                           capture_output=True, text=True)
        return r.returncode == 0

    def status(self) -> str:
        nssm = self._nssm()
        if not nssm:
            return "nssm_not_found"
        r = subprocess.run([nssm, "status", SERVICE_NAME],
                           capture_output=True, text=True)
        out = r.stdout.strip().lower()
        if "running"  in out: return "running"
        if "stopped"  in out: return "stopped"
        if "paused"   in out: return "paused"
        return "not_installed"
