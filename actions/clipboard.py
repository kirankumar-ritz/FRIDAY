"""
Clipboard Action — read from and write to Windows clipboard.
"""

import sys
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)


class ClipboardAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        if action == "clipboard_read":
            return self._read()
        elif action == "clipboard_write":
            return self._write(params.get("text", ""))
        elif action == "clipboard_clear":
            return self._write("")
        return ""

    def _read(self) -> str:
        try:
            import subprocess
            result = subprocess.run(
                'powershell -command "Get-Clipboard"',
                capture_output=True, text=True, shell=True, timeout=5
            )
            text = result.stdout.strip()
            if not text:
                return "Clipboard is empty."
            if len(text) > 250:
                preview = text[:250].rsplit(' ', 1)[0]
                return f"Clipboard has: {preview}... and more."
            return f"Clipboard says: {text}"
        except Exception as e:
            log.error(f"Clipboard read error: {e}")
            return "Couldn't read the clipboard."

    def _write(self, text: str) -> str:
        try:
            import subprocess
            if not text:
                subprocess.run('powershell -command "Set-Clipboard -Value \'\'"',
                               shell=True, timeout=5)
                return "Clipboard cleared."
            # Escape single quotes
            safe = text.replace("'", "''")
            subprocess.run(
                f"powershell -command \"Set-Clipboard -Value '{safe}'\"",
                shell=True, timeout=5
            )
            preview = text[:60] + ("..." if len(text) > 60 else "")
            log.info(f"Clipboard written: {preview}")
            return f"Copied to clipboard."
        except Exception as e:
            log.error(f"Clipboard write error: {e}")
            return "Couldn't write to clipboard."
