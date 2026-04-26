from __future__ import annotations

from typing import Optional
"""
Audio Utilities — pyaudio recording with noise cancellation + adaptive VAD.
noisereduce strips background hum/fan noise before passing to Whisper.
"""

import numpy as np
from utils.logger import get_logger
from utils.config import cfg

log = get_logger(__name__)

TARGET_RATE      = 16000
CHANNELS         = 1
MAX_SECONDS      = 10
SILENCE_CHUNKS   = 12
MIN_AUDIO_SECS   = 0.5
CALIBRATE_CHUNKS = 3
SPEECH_MULTIPLIER = 3.0

# Try importing noisereduce — gracefully skip if not installed
try:
    import noisereduce as nr
    _NR_AVAILABLE = True
except ImportError:
    _NR_AVAILABLE = False
    log.debug("noisereduce not installed — skipping noise cancellation")


def _resample(audio: np.ndarray, from_rate: int) -> np.ndarray:
    if from_rate == TARGET_RATE:
        return audio
    target_len = int(len(audio) * TARGET_RATE / from_rate)
    return np.interp(
        np.linspace(0, len(audio) - 1, target_len),
        np.arange(len(audio)),
        audio
    ).astype(np.float32)


def _denoise(audio: np.ndarray, sample_rate: int) -> np.ndarray:
    """
    Apply spectral noise reduction.
    Uses first 0.3s as noise profile (room tone / background hum).
    """
    if not _NR_AVAILABLE or len(audio) < sample_rate * 0.5:
        return audio
    try:
        noise_sample = audio[:int(sample_rate * 0.3)]
        reduced = nr.reduce_noise(
            y=audio,
            sr=sample_rate,
            y_noise=noise_sample,
            prop_decrease=0.85,   # aggressiveness 0-1
            stationary=False,     # handles variable noise
        )
        return reduced.astype(np.float32)
    except Exception as e:
        log.debug(f"Noise reduction skipped: {e}")
        return audio


def record_audio() -> Optional[np.ndarray]:
    """
    Record from mic until silence or MAX_SECONDS.
    Applies noise cancellation, resamples to 16kHz for Whisper.
    """
    try:
        import pyaudio
    except ImportError:
        log.error("pyaudio not installed")
        return None

    pa       = pyaudio.PyAudio()
    dev_info = pa.get_default_input_device_info()
    mic_rate = int(dev_info["defaultSampleRate"])
    mic_idx  = int(dev_info["index"])

    chunk_size = int(mic_rate * 0.1)
    max_chunks = int(MAX_SECONDS / 0.1)

    try:
        stream = pa.open(
            rate=mic_rate,
            channels=CHANNELS,
            format=pyaudio.paInt16,
            input=True,
            input_device_index=mic_idx,
            frames_per_buffer=chunk_size,
        )
    except Exception as e:
        log.error(f"Failed to open mic: {e}")
        pa.terminate()
        return None

    log.info("Recording... (speak now)")

    frames            = []
    silent_count      = 0
    recording_started = False
    calibration_buf   = []
    noise_floor       = None

    try:
        for i in range(max_chunks):
            raw   = stream.read(chunk_size, exception_on_overflow=False)
            chunk = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            rms   = float(np.sqrt(np.mean(chunk ** 2)))

            if noise_floor is None:
                calibration_buf.append(rms)
                if len(calibration_buf) >= CALIBRATE_CHUNKS:
                    noise_floor = max(np.mean(calibration_buf), 0.001)
                    log.debug(f"Noise floor: {noise_floor:.4f}, thresh: {noise_floor * SPEECH_MULTIPLIER:.4f}")
                continue

            thresh = noise_floor * SPEECH_MULTIPLIER
            frames.append(chunk)

            if rms > thresh:
                recording_started = True
                silent_count = 0
            elif recording_started:
                silent_count += 1
                if silent_count >= SILENCE_CHUNKS:
                    break
            else:
                frames.clear()

    except Exception as e:
        log.error(f"Recording error: {e}")
    finally:
        stream.stop_stream()
        stream.close()
        pa.terminate()

    if not frames:
        log.warning("No speech detected")
        return None

    audio    = np.concatenate(frames).flatten()
    audio    = _resample(audio, mic_rate)
    audio    = _denoise(audio, TARGET_RATE)   # noise cancellation at 16kHz
    duration = len(audio) / TARGET_RATE

    if duration < MIN_AUDIO_SECS:
        log.warning(f"Too short ({duration:.2f}s)")
        return None

    log.info(f"Captured {duration:.1f}s (noise cancellation: {'on' if _NR_AVAILABLE else 'off'})")
    return audio


def record_audio_until_silence() -> Optional[np.ndarray]:
    """Alias used by the conversational session loop."""
    return record_audio()
