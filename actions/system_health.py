"""
System Health Action — CPU, RAM, disk, battery, running processes.
Uses psutil which is already installed. No API key needed.
"""

from __future__ import annotations
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)


class SystemHealthAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        if action == "system_status":
            return self._full_status()
        elif action == "system_cpu":
            return self._cpu()
        elif action == "system_ram":
            return self._ram()
        elif action == "system_disk":
            return self._disk()
        elif action == "system_battery":
            return self._battery()
        elif action == "system_processes":
            return self._top_processes(params.get("count", 5))
        elif action == "system_kill":
            return self._kill_process(params.get("name", ""))
        return ""

    def _cpu(self) -> str:
        try:
            import psutil
            cpu  = psutil.cpu_percent(interval=0.5)
            freq = psutil.cpu_freq()
            cores = psutil.cpu_count(logical=False)
            freq_str = f" at {freq.current/1000:.1f} GHz" if freq else ""
            return f"CPU is at {cpu}%{freq_str}, {cores} physical cores."
        except Exception as e:
            return f"Couldn't read CPU: {e}"

    def _ram(self) -> str:
        try:
            import psutil
            ram  = psutil.virtual_memory()
            used = ram.used / (1024 ** 3)
            total= ram.total / (1024 ** 3)
            pct  = ram.percent
            return f"RAM is {pct}% used — {used:.1f} GB of {total:.1f} GB."
        except Exception as e:
            return f"Couldn't read RAM: {e}"

    def _disk(self) -> str:
        try:
            import psutil
            disk = psutil.disk_usage("C:\\" if __import__("sys").platform == "win32" else "/")
            used = disk.used / (1024 ** 3)
            total= disk.total / (1024 ** 3)
            free = disk.free / (1024 ** 3)
            return f"Disk is {disk.percent}% full — {free:.0f} GB free of {total:.0f} GB total."
        except Exception as e:
            return f"Couldn't read disk: {e}"

    def _battery(self) -> str:
        try:
            import psutil
            batt = psutil.sensors_battery()
            if not batt:
                return "No battery detected — probably a desktop."
            pct     = int(batt.percent)
            plugged = batt.power_plugged
            secs    = batt.secsleft
            status  = "charging" if plugged else "on battery"
            if not plugged and secs and secs != psutil.POWER_TIME_UNLIMITED:
                mins = secs // 60
                hrs  = mins // 60
                time_str = f", about {hrs}h {mins%60}m left" if hrs else f", about {mins} minutes left"
            else:
                time_str = ""
            return f"Battery is at {pct}%{time_str}, {status}."
        except Exception as e:
            return f"Couldn't read battery: {e}"

    def _full_status(self) -> str:
        parts = [self._cpu(), self._ram(), self._battery()]
        return " ".join(p for p in parts if p)

    def _top_processes(self, count: int = 5) -> str:
        try:
            import psutil
            procs = []
            for p in psutil.process_iter(["name", "cpu_percent", "memory_percent"]):
                try:
                    procs.append(p.info)
                except Exception:
                    pass
            procs.sort(key=lambda x: x.get("cpu_percent", 0), reverse=True)
            top = procs[:int(count)]
            if not top:
                return "No process data available."
            names = ", ".join(
                f"{p['name'].replace('.exe','')} ({p['cpu_percent']:.0f}% CPU)"
                for p in top if p.get("name")
            )
            return f"Top processes by CPU: {names}."
        except Exception as e:
            return f"Couldn't list processes: {e}"

    def _kill_process(self, name: str) -> str:
        if not name:
            return "Which process should I kill?"
        try:
            import psutil
            killed = []
            for p in psutil.process_iter(["name", "pid"]):
                try:
                    if name.lower() in p.info["name"].lower():
                        p.kill()
                        killed.append(p.info["name"])
                except Exception:
                    pass
            if killed:
                return f"Killed {', '.join(set(killed))}."
            return f"No process named {name} found."
        except Exception as e:
            return f"Couldn't kill process: {e}"
