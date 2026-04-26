"""
YouTube Action — search and play YouTube audio via yt-dlp + subprocess.
No API key required. Downloads and plays the best audio stream.

Requires: pip install yt-dlp  (added to requirements.txt)
Also needs ffmpeg on PATH for best quality (optional — works without it too).
"""

from __future__ import annotations
import subprocess
import threading
import os
import sys
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)

_player_proc = None
_player_lock = threading.Lock()


def _stop_current():
    global _player_proc
    with _player_lock:
        if _player_proc and _player_proc.poll() is None:
            _player_proc.terminate()
            _player_proc = None


class YouTubeAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        if action == "youtube_play":
            return self._play(params.get("query", ""))
        elif action == "youtube_stop":
            _stop_current()
            return "Stopped."
        return ""

    def _play(self, query: str) -> str:
        if not query:
            return "What should I play on YouTube?"

        try:
            import yt_dlp  # noqa — just checking it's installed
        except ImportError:
            return "YouTube playback needs yt-dlp. Run: pip install yt-dlp"

        _stop_current()

        def _stream():
            global _player_proc
            try:
                ydl_opts = {
                    "format": "bestaudio/best",
                    "quiet": True,
                    "no_warnings": True,
                    "default_search": "ytsearch1",
                    "noplaylist": True,
                }
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(f"ytsearch1:{query}", download=False)
                    if not info or not info.get("entries"):
                        log.warning(f"No YouTube results for: {query}")
                        return
                    entry = info["entries"][0]
                    url   = entry.get("url") or entry.get("webpage_url")
                    title = entry.get("title", query)
                    log.info(f"YouTube playing: {title}")

                if sys.platform == "win32":
                    # Use Windows Media Player via PowerShell or mpv if available
                    if _which("mpv"):
                        cmd = ["mpv", "--no-video", "--really-quiet", url]
                    elif _which("ffplay"):
                        cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", url]
                    else:
                        # Fallback: open in browser
                        subprocess.Popen(
                            f'start "" "{entry.get("webpage_url", url)}"',
                            shell=True
                        )
                        return
                else:
                    cmd = ["mpv", "--no-video", "--really-quiet", url]

                with _player_lock:
                    _player_proc = subprocess.Popen(
                        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                    )

            except Exception as e:
                log.error(f"YouTube stream error: {e}")

        t = threading.Thread(target=_stream, daemon=True)
        t.start()
        return f"Playing {query} from YouTube."


def _which(cmd: str) -> bool:
    import shutil
    return shutil.which(cmd) is not None
