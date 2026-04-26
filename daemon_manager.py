"""
Friday v8 — Daemon Manager (Cross-Platform)
============================================
Single entry point for installing and controlling
Friday as an always-on background daemon.

Auto-detects the OS and picks the right backend:
  Windows → Task Scheduler (default) or NSSM (if installed)
  Linux   → systemd user service
  macOS   → launchd LaunchAgent

Usage:
  python daemon_manager.py install    Install + start daemon
  python daemon_manager.py remove     Stop + uninstall daemon
  python daemon_manager.py start      Start daemon
  python daemon_manager.py stop       Stop daemon
  python daemon_manager.py restart    Restart daemon
  python daemon_manager.py status     Show current status
  python daemon_manager.py logs       Tail daemon logs
  python daemon_manager.py info       Show install paths and config

Examples:
  python daemon_manager.py install              Auto-detect OS
  python daemon_manager.py install --nssm       Force NSSM on Windows
  python daemon_manager.py install --system     System-wide (Linux/macOS, needs root)
  python daemon_manager.py status
  python daemon_manager.py logs --lines 100
"""

from __future__ import annotations

import sys
import os
import platform
import argparse
from pathlib import Path

# Ensure project root is on path
sys.path.insert(0, str(Path(__file__).parent))

from utils.logger import get_logger

log = get_logger("daemon_manager")

FRIDAY_DIR = Path(__file__).parent

# ─────────────────────────────────────────────────────────────────────────────
# Platform detection + backend selection
# ─────────────────────────────────────────────────────────────────────────────

def _get_backend(args):
    system = platform.system()

    if system == "Windows":
        if getattr(args, "nssm", False):
            from daemon.windows_service import NSSMDaemon
            d = NSSMDaemon()
            if not d.is_available():
                print("ERROR: NSSM not found. Download from nssm.cc and add to PATH.")
                print("       Falling back to Task Scheduler.")
                from daemon.windows_service import TaskSchedulerDaemon
                return TaskSchedulerDaemon(), "Task Scheduler"
            return d, "NSSM Windows Service"
        else:
            from daemon.windows_service import TaskSchedulerDaemon
            return TaskSchedulerDaemon(), "Task Scheduler"

    elif system == "Linux":
        system_wide = getattr(args, "system", False)
        from daemon.linux_service import SystemdDaemon
        return SystemdDaemon(system_wide=system_wide), \
               f"systemd ({'system' if system_wide else 'user'})"

    elif system == "Darwin":
        system_wide = getattr(args, "system", False)
        from daemon.macos_service import LaunchdDaemon
        return LaunchdDaemon(system_wide=system_wide), \
               f"launchd ({'LaunchDaemon' if system_wide else 'LaunchAgent'})"

    else:
        print(f"ERROR: Unsupported OS: {system}")
        sys.exit(1)


# ─────────────────────────────────────────────────────────────────────────────
# Pre-flight checks
# ─────────────────────────────────────────────────────────────────────────────

def _preflight():
    """Check that Friday is correctly configured before installing daemon."""
    issues = []

    env_file = FRIDAY_DIR / ".env"
    if not env_file.exists():
        issues.append(".env file missing — copy .env.example and fill in your API keys")

    config_file = FRIDAY_DIR / "config.yaml"
    if not config_file.exists():
        issues.append("config.yaml missing")

    main_py = FRIDAY_DIR / "main.py"
    if not main_py.exists():
        issues.append("main.py missing — are you running from the right directory?")

    # Check Python version
    if sys.version_info < (3, 10):
        issues.append(f"Python 3.10+ required (found {sys.version})")

    # Check at least one API key is set
    env_content = env_file.read_text() if env_file.exists() else ""
    llm_keys = ["GROQ_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_API_KEY",
                "OPENAI_API_KEY", "DEEPSEEK_API_KEY"]
    has_key = any(k + "=" in env_content and f"{k}=\n" not in env_content
                  and f"{k}= \n" not in env_content
                  for k in llm_keys)
    if not has_key:
        issues.append("No LLM API key found in .env — Friday won't be able to think")

    if issues:
        print("\n⚠  Pre-flight checks failed:")
        for i in issues:
            print(f"   • {i}")
        print()
        if input("Install anyway? [y/N] ").strip().lower() != "y":
            sys.exit(1)

    return True


# ─────────────────────────────────────────────────────────────────────────────
# Commands
# ─────────────────────────────────────────────────────────────────────────────

def cmd_install(backend, name: str):
    print(f"\n  Installing Friday daemon via {name}...")
    _preflight()

    ok = backend.install()
    if ok:
        print(f"  ✓  Daemon installed ({name})")
        # Auto-start after install
        started = backend.start()
        if started:
            print(f"  ✓  Friday is now running in the background")
        else:
            print(f"  !  Install succeeded but auto-start failed — run: python daemon_manager.py start")
        print()
        print("  Friday will now start automatically on every login/reboot.")
        print("  To stop:   python daemon_manager.py stop")
        print("  To remove: python daemon_manager.py remove")
    else:
        print(f"  ✗  Install failed — check logs for details")
        sys.exit(1)


def cmd_remove(backend, name: str):
    print(f"\n  Removing Friday daemon ({name})...")
    ok = backend.remove()
    if ok:
        print(f"  ✓  Daemon removed. Friday will no longer start automatically.")
    else:
        print(f"  !  Remove may have partially failed — check manually")


def cmd_start(backend, name: str):
    print(f"\n  Starting Friday daemon ({name})...")
    ok = backend.start()
    if ok:
        print(f"  ✓  Started")
    else:
        print(f"  ✗  Start failed — is the daemon installed? Run: python daemon_manager.py install")


def cmd_stop(backend, name: str):
    print(f"\n  Stopping Friday daemon ({name})...")
    ok = backend.stop()
    print(f"  ✓  Stopped" if ok else "  !  Stop failed (may not be running)")


def cmd_restart(backend, name: str):
    cmd_stop(backend, name)
    import time; time.sleep(2)
    cmd_start(backend, name)


def cmd_status(backend, name: str):
    print(f"\n  Friday Daemon Status ({name})")
    print(f"  {'─' * 40}")

    status = backend.status()
    icon   = "✓" if "running" in status.lower() or status == "active" else "○"
    print(f"  {icon}  Status:   {status}")
    print(f"     Backend:  {name}")
    print(f"     OS:       {platform.system()} {platform.release()}")
    print(f"     Python:   {sys.executable}")
    print(f"     Dir:      {FRIDAY_DIR}")

    installed = backend.is_installed() if hasattr(backend, "is_installed") else True
    print(f"     Installed: {'yes' if installed else 'no'}")

    log_file = FRIDAY_DIR / "logs" / "friday_daemon.log"
    if log_file.exists():
        size = log_file.stat().st_size // 1024
        print(f"     Log:      {log_file} ({size} KB)")
    print()


def cmd_logs(backend, name: str, lines: int = 50):
    print(f"\n  Friday Daemon Logs (last {lines} lines)\n  {'─' * 40}")
    if hasattr(backend, "logs"):
        print(backend.logs(lines=lines))
    else:
        log_file = FRIDAY_DIR / "logs" / "friday_daemon.log"
        if log_file.exists():
            all_lines = log_file.read_text(encoding="utf-8").splitlines()
            print("\n".join(all_lines[-lines:]))
        else:
            print("  No log file found.")


def cmd_info(backend, name: str):
    print(f"\n  Friday v8 — Daemon Info")
    print(f"  {'─' * 40}")
    print(f"  OS:           {platform.system()} {platform.release()}")
    print(f"  Backend:      {name}")
    print(f"  Python:       {sys.executable}")
    print(f"  Friday dir:   {FRIDAY_DIR}")
    print(f"  Workspace:    {FRIDAY_DIR / 'workspace'}")
    print(f"  Memory DB:    {FRIDAY_DIR / 'friday_memory.db'}")
    print(f"  Skills dir:   {FRIDAY_DIR / 'friday_skills'}")
    print(f"  Config:       {FRIDAY_DIR / 'config.yaml'}")
    print(f"  .env:         {FRIDAY_DIR / '.env'}")
    print(f"  Logs:         {FRIDAY_DIR / 'logs'}")
    print()
    print(f"  Workspace files:")
    ws_dir = FRIDAY_DIR / "workspace"
    for f in ["SOUL.md", "AGENTS.md", "HEARTBEAT.md", "USER.md", "MEMORY.md"]:
        path   = ws_dir / f
        exists = "✓" if path.exists() else "✗ (missing)"
        print(f"    {exists}  {f}")
    print()


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Friday v8 Daemon Manager",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__
    )
    parser.add_argument("command",
        choices=["install", "remove", "start", "stop", "restart", "status", "logs", "info"],
        help="Command to run"
    )
    parser.add_argument("--nssm",   action="store_true", help="Windows: use NSSM instead of Task Scheduler")
    parser.add_argument("--system", action="store_true", help="Linux/macOS: install as system-wide service (needs root)")
    parser.add_argument("--lines",  type=int, default=50, help="Number of log lines to show (default: 50)")

    args    = parser.parse_args()
    backend, name = _get_backend(args)

    dispatch = {
        "install": lambda: cmd_install(backend, name),
        "remove":  lambda: cmd_remove(backend, name),
        "start":   lambda: cmd_start(backend, name),
        "stop":    lambda: cmd_stop(backend, name),
        "restart": lambda: cmd_restart(backend, name),
        "status":  lambda: cmd_status(backend, name),
        "logs":    lambda: cmd_logs(backend, name, lines=args.lines),
        "info":    lambda: cmd_info(backend, name),
    }

    dispatch[args.command]()


if __name__ == "__main__":
    main()
