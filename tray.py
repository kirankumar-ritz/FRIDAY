"""
Friday System Tray — Windows tray icon with right-click menu.
Runs alongside the main engine. Shows Friday status in the tray.
Requires: pip install pystray Pillow
"""

import threading
import sys
from pathlib import Path
from utils.logger import get_logger

log = get_logger(__name__)

# Shared state
_tray_icon = None
_status    = "Standby"


def _create_image(color: str = "#00d4ff"):
    """Create a simple circular tray icon."""
    try:
        from PIL import Image, ImageDraw
        size  = 64
        img   = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(img)
        # Outer ring
        draw.ellipse([2, 2, size-2, size-2], outline=color, width=4)
        # Inner dot
        draw.ellipse([20, 20, size-20, size-20], fill=color)
        return img
    except ImportError:
        return None


def update_status(status: str):
    """Update tray tooltip with current Friday status."""
    global _status
    _status = status
    if _tray_icon:
        try:
            _tray_icon.title = f"Friday — {status}"
        except Exception:
            pass


def launch_tray(stop_callback=None):
    """Launch system tray icon in background thread."""
    try:
        import pystray
        from PIL import Image
    except ImportError:
        log.debug("pystray/Pillow not installed — tray icon disabled. Run: pip install pystray Pillow")
        return

    img = _create_image()
    if img is None:
        return

    def on_quit(icon, item):
        icon.stop()
        if stop_callback:
            stop_callback()

    def on_status(icon, item):
        pass  # Shows current status

    menu = pystray.Menu(
        pystray.MenuItem(lambda text: f"Friday — {_status}", on_status, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit Friday", on_quit),
    )

    global _tray_icon
    _tray_icon = pystray.Icon(
        name="Friday",
        icon=img,
        title="Friday — Standby",
        menu=menu,
    )

    def _run():
        try:
            _tray_icon.run()
        except Exception as e:
            log.debug(f"Tray error: {e}")

    t = threading.Thread(target=_run, daemon=True, name="FridayTray")
    t.start()
    log.info("System tray icon launched.")
