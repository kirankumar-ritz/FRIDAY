"""
Screen Awareness — reads active window, screen text (OCR), takes screenshots.
Windows: uses pywin32 for window info, pytesseract for OCR.
"""

import subprocess
import sys
import os
import tempfile
from pathlib import Path
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)


class ScreenAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        if action == "screen_read":
            return self._read_screen(params.get("mode", "window"))
        elif action == "screenshot":
            return self._take_screenshot(params.get("path", ""))
        elif action == "screen_ocr":
            return self._ocr_screen()
        return ""

    def _read_screen(self, mode: str) -> str:
        """Read active window title and app name."""
        if sys.platform != "win32":
            return "Screen reading is Windows-only."
        try:
            import ctypes
            user32  = ctypes.windll.user32
            hwnd    = user32.GetForegroundWindow()
            length  = user32.GetWindowTextLengthW(hwnd)
            buf     = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title   = buf.value.strip()

            # Get process name
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            try:
                import psutil
                proc = psutil.Process(pid.value)
                app  = proc.name().replace(".exe", "")
            except Exception:
                app = "unknown app"

            if title:
                return f"You're in {app}, with '{title}' open."
            return f"Active app is {app}."

        except Exception as e:
            log.error(f"Screen read error: {e}")
            return "Couldn't read the screen."

    def _take_screenshot(self, save_path: str = "") -> str:
        """Take a screenshot and save it."""
        try:
            import PIL.ImageGrab as ImageGrab
        except ImportError:
            return "Screenshot needs Pillow. Run: pip install Pillow"

        try:
            img = ImageGrab.grab()
            if not save_path:
                desktop = Path.home() / "Desktop"
                desktop.mkdir(exist_ok=True)
                save_path = str(desktop / "nova_screenshot.png")
            img.save(save_path)
            log.info(f"Screenshot saved: {save_path}")
            return f"Screenshot saved to your Desktop."
        except Exception as e:
            log.error(f"Screenshot error: {e}")
            return "Couldn't take a screenshot."

    def _ocr_screen(self) -> str:
        """Read text visible on screen using OCR."""
        try:
            import PIL.ImageGrab as ImageGrab
        except ImportError:
            return "OCR needs Pillow. Run: pip install Pillow"

        try:
            import pytesseract
        except ImportError:
            return "OCR needs pytesseract. Run: pip install pytesseract"

        try:
            img  = ImageGrab.grab()
            text = pytesseract.image_to_string(img)
            text = " ".join(text.split())  # collapse whitespace
            if len(text) > 300:
                text = text[:300] + "..."
            return text if text.strip() else "No readable text found on screen."
        except Exception as e:
            log.error(f"OCR error: {e}")
            return "Couldn't read screen text."
