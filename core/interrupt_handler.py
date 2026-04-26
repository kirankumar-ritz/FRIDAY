"""
Friday v8 — Interrupt Handler
================================
Runs as a parallel daemon thread during TTS playback.
Monitors the microphone energy level. If the user starts speaking
while Friday is talking, it sets a stop flag immediately.

The OutputRouter checks this flag between sentence chunks and stops
sending audio — making Friday responsive mid-sentence.

Design:
  - Separate PyAudio stream (does NOT share with VAD recorder)
  - 50ms chunks @ 16kHz → <1 frame latency on detection
  - 3 consecutive above-threshold chunks to avoid speaker bleed
  - Energy threshold tunable via config.yaml: interrupt.energy_threshold
  - Completely silent when not actively monitoring (no CPU waste)

Integration:
    handler = InterruptHandler()
    handler.start_monitoring()       # call just before TTS speaks
    ...TTS is playing...
    if handler.was_interrupted:
        stop_speaking()
    handler.stop_monitoring()        # call when TTS finishes naturally
"""

from __future__ import annotations

import threading
import time
from utils.logger import get_logger

log = get_logger(__name__)


def _get_interrupt_cfg() -> dict:
    try:
        from utils.config import cfg
        return cfg.get("interrupt", {})
    except Exception:
        return {}


class InterruptHandler:
    """
    Monitors microphone energy during TTS playback.
    Sets `was_interrupted = True` when user speech is detected.
    """

    # Defaults — override via config.yaml: interrupt.*
    DEFAULT_ENERGY_THRESHOLD = 0.015   # float32 RMS (tune for your mic/room)
    DEFAULT_CONFIRM_CHUNKS   = 3       # consecutive above-threshold chunks
    CHUNK_SIZE               = 800     # frames @ 16kHz = 50ms
    SAMPLE_RATE              = 16000

    def __init__(self):
        self._stop_flag    = threading.Event()   # set when user speech detected
        self._active_flag  = threading.Event()   # TTS is currently playing
        self._thread: threading.Thread | None = None

        # Load config
        icfg = _get_interrupt_cfg()
        self._energy_threshold = float(icfg.get("energy_threshold", self.DEFAULT_ENERGY_THRESHOLD))
        self._confirm_chunks   = int(icfg.get("confirm_chunks", self.DEFAULT_CONFIRM_CHUNKS))
        self._enabled          = icfg.get("enabled", True)

        log.debug(
            f"[InterruptHandler] threshold={self._energy_threshold} "
            f"confirm={self._confirm_chunks} enabled={self._enabled}"
        )

    # ── Public API ────────────────────────────────────────────────────────────

    def start_monitoring(self):
        """Call immediately before TTS begins speaking."""
        if not self._enabled:
            return
        self._stop_flag.clear()
        self._active_flag.set()
        self._thread = threading.Thread(
            target=self._monitor_loop,
            daemon=True,
            name="friday-interrupt-monitor",
        )
        self._thread.start()
        log.debug("[InterruptHandler] Monitoring started")

    def stop_monitoring(self):
        """Call when TTS finishes naturally (not interrupted)."""
        self._active_flag.clear()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.3)
        log.debug("[InterruptHandler] Monitoring stopped")

    def reset(self):
        """Clear the interrupt flag for the next TTS delivery."""
        self._stop_flag.clear()

    @property
    def was_interrupted(self) -> bool:
        """True if user speech was detected during TTS playback."""
        return self._stop_flag.is_set()

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    # ── Monitor loop (runs in daemon thread) ──────────────────────────────────

    def _monitor_loop(self):
        """
        Opens a PyAudio stream to monitor mic energy during TTS.
        
        IMPORTANT: Only runs when TTS is actively speaking.
        Uses exception_on_overflow=False and short chunk sizes to 
        minimise latency and avoid blocking the main recording path.
        
        If the mic is busy (OSError on open), interrupt monitoring is 
        silently skipped for this TTS delivery — Friday finishes speaking 
        normally. This is safe: the next _capture_turn() will hear the user.
        """
        try:
            import pyaudio
            import numpy as np
        except ImportError as e:
            log.warning(f"[InterruptHandler] Missing dependency: {e} — interrupt disabled")
            return

        pa     = None
        stream = None
        try:
            pa = pyaudio.PyAudio()
            try:
                stream = pa.open(
                    rate              = self.SAMPLE_RATE,
                    channels          = 1,
                    format            = pyaudio.paInt16,
                    input             = True,
                    frames_per_buffer = self.CHUNK_SIZE,
                )
            except OSError as e:
                # Mic is busy — another stream (record_audio) has it locked.
                # This is fine: skip interrupt monitoring for this delivery.
                log.debug(f"[InterruptHandler] Mic busy, skipping interrupt monitor: {e}")
                pa.terminate()
                return

            consecutive = 0

            while self._active_flag.is_set():
                try:
                    raw = stream.read(self.CHUNK_SIZE, exception_on_overflow=False)
                except OSError:
                    break

                chunk = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                rms   = float(np.sqrt(np.mean(chunk ** 2)))

                if rms > self._energy_threshold:
                    consecutive += 1
                    log.debug(f"[InterruptHandler] Energy={rms:.4f} consecutive={consecutive}")
                    if consecutive >= self._confirm_chunks:
                        log.info(
                            f"[InterruptHandler] User speech detected "
                            f"(rms={rms:.4f}) — interrupt!"
                        )
                        self._stop_flag.set()
                        self._active_flag.clear()
                        break
                else:
                    consecutive = 0

        except Exception as e:
            log.warning(f"[InterruptHandler] Monitor error: {e}")
        finally:
            try:
                if stream:
                    stream.stop_stream()
                    stream.close()
            except Exception:
                pass
            try:
                if pa:
                    pa.terminate()
            except Exception:
                pass


# ─────────────────────────────────────────────────────────────────────────────
# Singleton
# ─────────────────────────────────────────────────────────────────────────────

_handler: InterruptHandler | None = None

def get_interrupt_handler() -> InterruptHandler:
    global _handler
    if _handler is None:
        _handler = InterruptHandler()
    return _handler
