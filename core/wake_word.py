"""
Wake Word Engine — OpenWakeWord with cooldown to prevent false triggers.
- Adaptive cooldown: 2s after each detection prevents double-fires
- Fully closes pyaudio before STT records (prevents mic conflict)
- Auto-detects mic sample rate and resamples to 16kHz
"""

import time
import numpy as np
from utils.logger import get_logger
from utils.config import cfg

log = get_logger(__name__)

DEFAULT_THRESHOLD = 0.5
TARGET_RATE       = 16000
CHUNK_MS          = 80
COOLDOWN_SECS     = 2.0   # min seconds between detections


class WakeWordEngine:
    def __init__(self):
        self._keyword      = cfg["wake_word"].get("keyword", "hey_jarvis")
        self._display_name = cfg["wake_word"].get("display_name", "Friday")
        self._threshold    = float(cfg["wake_word"].get("sensitivity", DEFAULT_THRESHOLD))
        self._last_detect = 0.0   # timestamp of last detection

        try:
            import openwakeword
            from openwakeword.model import Model
            self._Model         = Model
            self._openwakeword  = openwakeword
        except ImportError:
            raise ImportError("pip install openwakeword onnxruntime")

        try:
            import pyaudio
            self._pyaudio_mod = pyaudio
        except ImportError:
            raise ImportError("pip install pyaudio")

        # Detect mic native rate
        pa       = self._pyaudio_mod.PyAudio()
        dev      = pa.get_default_input_device_info()
        self._mic_rate  = int(dev["defaultSampleRate"])
        self._mic_index = int(dev["index"])
        pa.terminate()

        self._chunk_size = int(self._mic_rate * CHUNK_MS / 1000)
        self._session_manager = None

        log.info(f"Mic sample rate: {self._mic_rate} Hz")
        if self._mic_rate != TARGET_RATE:
            log.info(f"Resampling {self._mic_rate} → {TARGET_RATE} Hz")

        log.info("Loading OpenWakeWord models...")
        self._openwakeword.utils.download_models()

        self._model = self._Model(
            wakeword_models=[self._keyword],
            inference_framework="onnx",
        )

        self._pa     = None
        self._stream = None
        self._open_stream()

        log.info(f"Wake word ready — say 'Hey Friday' to trigger (model: {self._keyword}, threshold={self._threshold})")

    def set_session_manager(self, session_manager):
        self._session_manager = session_manager

    def on_wake(self):
        if self._session_manager is not None:
            self._session_manager.start_session()

    def _open_stream(self):
        self._pa = self._pyaudio_mod.PyAudio()
        self._stream = self._pa.open(
            rate=self._mic_rate,
            channels=1,
            format=self._pa.get_format_from_width(2),
            input=True,
            input_device_index=self._mic_index,
            frames_per_buffer=self._chunk_size,
        )

    def _close_stream(self):
        try:
            if self._stream:
                self._stream.stop_stream()
                self._stream.close()
                self._stream = None
        except Exception as e:
            log.debug(f"Stream close: {e}")
        try:
            if self._pa:
                self._pa.terminate()
                self._pa = None
        except Exception as e:
            log.debug(f"PyAudio terminate: {e}")

    def _resample(self, audio: np.ndarray) -> np.ndarray:
        if self._mic_rate == TARGET_RATE:
            return audio
        target_len = int(len(audio) * TARGET_RATE / self._mic_rate)
        return np.interp(
            np.linspace(0, len(audio) - 1, target_len),
            np.arange(len(audio)),
            audio.astype(np.float32)
        ).astype(np.int16)

    def wait_for_wake_word(self) -> bool:
        """
        Read one 80ms chunk, check for wake word.
        Returns True on detection (with cooldown guard).
        """
        try:
            raw   = self._stream.read(self._chunk_size, exception_on_overflow=False)
            audio = np.frombuffer(raw, dtype=np.int16)
            audio = self._resample(audio)

            predictions = self._model.predict(audio)
            score       = predictions.get(self._keyword, 0.0)

            if score >= self._threshold:
                now = time.time()
                # Cooldown — ignore re-triggers within COOLDOWN_SECS
                if now - self._last_detect < COOLDOWN_SECS:
                    log.debug(f"Wake word suppressed by cooldown (score={score:.2f})")
                    return False

                self._last_detect = now
                log.info(f"Wake word detected! (confidence: {score:.2f})")
                # Fully close mic so recording can open it
                self._close_stream()
                time.sleep(0.6)
                return True

        except OSError as e:
            log.warning(f"Audio stream error: {e}")
            # Try to recover
            try:
                self._close_stream()
                time.sleep(0.3)
                self._open_stream()
            except Exception:
                pass

        return False

    def resume(self):
        """Reopen mic after STT finishes."""
        time.sleep(0.8)
        try:
            self._open_stream()
            log.debug("Wake word stream resumed.")
        except Exception as e:
            log.warning(f"Could not resume wake word: {e}")

    def stop(self):
        self._close_stream()
        log.info("Wake word engine stopped.")
