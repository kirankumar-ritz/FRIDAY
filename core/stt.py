"""
Speech-to-Text — Whisper (default) or Sarvam Saaras v3 (Indian-English optimised).
Switch provider in config.yaml: stt.provider: whisper | sarvam
"""

import numpy as np
import time
import os
from utils.logger import get_logger
from utils.config import cfg

log = get_logger(__name__)

WHISPER_PROMPT = (
    "Hey Friday. Open Chrome, VS Code, Spotify. "
    "Search for, play music, pause, next song, previous. "
    "Set a timer, remind me, what is the weather, "
    "turn volume up, turn it down, mute, brightness, "
    "take a screenshot, what app is open, "
    "send email, read my emails, find a file."
)

HALLUCINATIONS = {
    "thank you", "thanks for watching", "please subscribe",
    "you", ".", "..", "...", "bye", "goodbye", "thanks",
    "thank you for watching", "see you next time",
    "like and subscribe", "click the bell",
    "i prefer", "i prefer.", "hmm", "um", "uh",
    "subtitles by", "transcribed by", "captions by",
    "[music]", "[applause]", "[laughter]",
}

# Max times a single word/phrase may repeat before we consider it a
# hallucination loop (Whisper sometimes gets stuck repeating a fragment).
_MAX_PHRASE_REPEATS = 4


def _is_hallucination_loop(text: str) -> bool:
    """
    Detect Whisper repetition loops like:
      "I prefer, I prefer, I prefer, I prefer, ..."
    Returns True if any short phrase repeats > _MAX_PHRASE_REPEATS times.
    """
    words = text.lower().split()
    if len(words) < _MAX_PHRASE_REPEATS * 2:
        return False
    # Check bigrams and trigrams for repeated runs
    for n in (1, 2, 3):
        ngrams = [" ".join(words[i:i+n]) for i in range(len(words) - n + 1)]
        if not ngrams:
            continue
        most_common = max(set(ngrams), key=ngrams.count)
        if ngrams.count(most_common) > _MAX_PHRASE_REPEATS:
            return True
    return False


class SpeechToText:
    def __init__(self):
        self._provider = cfg["stt"].get("provider", "whisper").lower()
        if self._provider == "sarvam":
            self._init_sarvam()
        else:
            self._init_whisper()

    def _init_whisper(self):
        import whisper
        model_name = cfg["stt"]["model"]
        device     = cfg["stt"]["device"]
        log.info(f"Loading Whisper '{model_name}' on {device}...")
        self._model    = whisper.load_model(model_name, device=device)
        self._language = cfg["stt"]["language"]
        log.info("Whisper ready.")

    def _init_sarvam(self):
        self._sarvam_key = os.getenv("SARVAM_API_KEY", "")
        if not self._sarvam_key:
            log.warning("SARVAM_API_KEY not set — falling back to Whisper")
            self._provider = "whisper"
            self._init_whisper()
            return
        log.info("Sarvam Saaras v3 STT ready (Indian-English optimised).")

    def transcribe(self, audio_data: np.ndarray) -> str:
        if self._provider == "sarvam":
            return self._transcribe_sarvam(audio_data)
        return self._transcribe_whisper(audio_data)

    def _transcribe_whisper(self, audio_data: np.ndarray) -> str:
        t0 = time.perf_counter()
        try:
            result = self._model.transcribe(
                audio_data,
                language=self._language,
                fp16=False,
                temperature=0,
                initial_prompt=WHISPER_PROMPT,
                condition_on_previous_text=False,
                no_speech_threshold=0.6,       # raised: discard low-confidence silence
                logprob_threshold=-1.0,
                compression_ratio_threshold=1.8,  # lowered: reject repetitive output sooner
            )
            text    = result["text"].strip()
            elapsed = time.perf_counter() - t0
            if text.lower() in HALLUCINATIONS or len(text) < 2:
                return ""
            if _is_hallucination_loop(text):
                log.warning(f"Whisper hallucination loop detected — discarding: '{text[:60]}...'")
                return ""
            cleaned = text.strip(".,!?-– ")
            if len(cleaned) < 2:
                return ""
            log.info(f"STT/Whisper ({elapsed:.2f}s): '{text}'")
            return text
        except Exception as e:
            log.error(f"Whisper failed: {e}")
            return ""

    def _transcribe_sarvam(self, audio_data: np.ndarray) -> str:
        import io, wave, json, urllib.request
        t0 = time.perf_counter()
        try:
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes((audio_data * 32767).astype(np.int16).tobytes())
            wav_bytes = buf.getvalue()

            boundary = "FridaySTTBoundary"
            body = (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
                f"Content-Type: audio/wav\r\n\r\n"
            ).encode() + wav_bytes + f"\r\n--{boundary}\r\n".encode() + (
                f'Content-Disposition: form-data; name="model"\r\n\r\nsaaras:v3\r\n'
                f"--{boundary}--\r\n"
            ).encode()

            req = urllib.request.Request(
                "https://api.sarvam.ai/speech-to-text",
                data=body,
                headers={
                    "api-subscription-key": self._sarvam_key,
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.loads(r.read())

            text    = data.get("transcript", "").strip()
            elapsed = time.perf_counter() - t0
            if not text or len(text) < 2:
                return ""
            log.info(f"STT/Sarvam ({elapsed:.2f}s): '{text}'")
            return text
        except Exception as e:
            log.error(f"Sarvam STT failed: {e}")
            return ""
