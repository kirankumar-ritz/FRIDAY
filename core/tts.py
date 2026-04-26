from __future__ import annotations

from typing import Callable, List, Optional

import os
import re
import subprocess
import tempfile
import threading

from utils.config import cfg
from utils.logger import get_logger

log = get_logger(__name__)

VOICE_PRESETS = {
    "rachel": "21m00Tcm4TlvDq8ikWAM",
    "sarah": "EXAVITQu4vr4xnSDxMaL",
    "jessica": "cgSgspJ2msm6clMCkdW9",
    "laura": "FGY2WhTYpPnrIDTdsKH5",
    "charlie": "IKne5meyi135sdul4lqn",
    "george": "JBFqnCBsd6RMkjVDRZzb",
    "liam": "TX3LPaxmHKxFdv7VOQHJ",
    "adam": "pNInz6obpgDQGcFmaJgB",
    "fin": "D38z5RcWu1voky8WS1ja",
    "domi": "AZnzlk1XvdvUeBnXmlld",
    "josh": "TxGEqnHWrfWFTfGW9XjX",
    "antoni": "ErXwobaYiN019PkySvjV",
}


def _make_voice_settings():
    try:
        from elevenlabs import VoiceSettings

        return VoiceSettings(
            stability=0.45,
            similarity_boost=0.80,
            style=0.30,
            use_speaker_boost=True,
        )
    except (ImportError, TypeError):
        return {
            "stability": 0.45,
            "similarity_boost": 0.80,
            "style": 0.30,
            "use_speaker_boost": True,
        }


def _split_sentences(text: str) -> List[str]:
    text = text.strip()
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+", text)
    merged = []
    buf = ""
    for part in parts:
        buf = (buf + " " + part).strip() if buf else part
        if len(buf) >= 40:
            merged.append(buf)
            buf = ""
    if buf:
        merged.append(buf)
    return merged if merged else [text]


class TextToSpeech:
    def __init__(self):
        self._engine = None
        self._provider = cfg["tts"]["provider"]
        self._speak_chunk = self._load_provider(self._provider)
        self._state_lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._speaking = threading.Event()
        log.info(f"TTS ready — provider: {self._provider}")

    @property
    def is_speaking(self) -> bool:
        return self._speaking.is_set()

    def speak(self, text: str):
        self.stop(wait=True)
        self._speak_sequence(text)

    def speak_async(self, text: str):
        if not text or not text.strip():
            return
        self.stop(wait=False)
        self._stop_event.clear()
        worker = threading.Thread(
            target=self._speak_sequence,
            args=(text,),
            daemon=True,
            name="FridayTTS",
        )
        with self._state_lock:
            self._worker = worker
        worker.start()

    def stop(self, wait: bool = False):
        self._stop_event.set()
        try:
            if self._engine is not None:
                self._engine.stop()
        except Exception:
            pass
        worker = None
        with self._state_lock:
            worker = self._worker
        if wait and worker and worker.is_alive():
            worker.join(timeout=1.0)
        self._speaking.clear()

    def wait_until_done(self, timeout: Optional[float] = None) -> bool:
        with self._state_lock:
            worker = self._worker
        if not worker:
            return True
        worker.join(timeout=timeout)
        return not worker.is_alive()

    def _speak_sequence(self, text: str):
        if not text or not text.strip():
            return
        self._speaking.set()
        try:
            for chunk in _split_sentences(text):
                if self._stop_event.is_set():
                    break
                try:
                    self._speak_chunk(chunk)
                except Exception as e:
                    log.error(f"TTS failed: {e} — falling back to pyttsx3")
                    # Permanently switch so the next chunk also uses pyttsx3
                    pyttsx3_fn = TextToSpeech._make_pyttsx3_static()
                    self._speak_chunk = pyttsx3_fn
                    try:
                        pyttsx3_fn(chunk)
                    except Exception as e2:
                        log.error(f"pyttsx3 fallback also failed: {e2}")
        finally:
            self._speaking.clear()
            if not self._stop_event.is_set():
                with self._state_lock:
                    self._worker = None

    def _load_provider(self, provider: str) -> Callable[[str], None]:
        if provider == "elevenlabs":
            return self._make_elevenlabs()
        if provider == "coqui":
            return self._make_coqui()
        return self._make_pyttsx3()

    def _make_elevenlabs(self) -> Callable[[str], None]:
        api_key = os.getenv("ELEVENLABS_API_KEY", "")
        if not api_key or api_key.startswith("paste-") or api_key == "your-elevenlabs-key-here":
            log.warning("ELEVENLABS_API_KEY not set — using pyttsx3")
            return self._make_pyttsx3()

        voice_cfg = cfg["tts"].get("elevenlabs_voice_id", "rachel")
        voice_id = VOICE_PRESETS.get(voice_cfg.lower(), voice_cfg)
        model_id = cfg["tts"].get("elevenlabs_model", "eleven_turbo_v2_5")

        try:
            from elevenlabs.client import ElevenLabs
            client = ElevenLabs(api_key=api_key)
            log.info(f"ElevenLabs ready — voice: {voice_cfg} ({voice_id}), model: {model_id}")
        except ImportError:
            log.warning("elevenlabs package not installed — using pyttsx3")
            return self._make_pyttsx3()

        voice_settings = _make_voice_settings()

        # Detect which TTS interface this ElevenLabs client exposes.
        # SDK ≥1.0: client.text_to_speech.convert() / convert_as_stream()
        # SDK <1.0: client.generate()
        # IMPORTANT: In SDK ≥1.0, `from elevenlabs import play, stream` returns
        # *modules*, not functions — never call them directly. We use our own
        # audio playback helpers (_play_mp3_bytes / _stream_mp3) instead.
        _tts_iface    = client.text_to_speech
        _has_stream   = callable(getattr(_tts_iface, "convert_as_stream", None))
        _has_convert  = callable(getattr(_tts_iface, "convert", None))
        _has_generate = callable(getattr(client, "generate", None))

        log.debug(
            f"ElevenLabs caps — stream={_has_stream}, "
            f"convert={_has_convert}, generate={_has_generate}"
        )

        def _speak(text: str):
            try:
                # Path 1: modern SDK — streaming (lowest latency)
                if _has_stream:
                    try:
                        audio_stream = _tts_iface.convert_as_stream(
                            text=text,
                            voice_id=voice_id,
                            model_id=model_id,
                            output_format="mp3_44100_128",
                            voice_settings=voice_settings,
                        )
                        _stream_mp3(audio_stream)
                        return
                    except (TypeError, AttributeError):
                        pass

                # Path 2: modern SDK — buffered convert
                if _has_convert:
                    try:
                        audio_bytes = _collect_audio(
                            _tts_iface.convert(
                                text=text,
                                voice_id=voice_id,
                                model_id=model_id,
                                output_format="mp3_44100_128",
                                voice_settings=voice_settings,
                            )
                        )
                        _play_mp3_bytes(audio_bytes)
                        return
                    except (TypeError, AttributeError):
                        audio_bytes = _collect_audio(
                            _tts_iface.convert(
                                text=text,
                                voice_id=voice_id,
                                model_id=model_id,
                                output_format="mp3_44100_128",
                            )
                        )
                        _play_mp3_bytes(audio_bytes)
                        return

                # Path 3: legacy SDK — client.generate()
                if _has_generate:
                    audio_bytes = _collect_audio(
                        client.generate(text=text, voice=voice_id, model=model_id)
                    )
                    _play_mp3_bytes(audio_bytes)
                    return

                # Nothing worked — fall back to pyttsx3
                log.warning(
                    "ElevenLabs client has no usable TTS method — falling back to pyttsx3"
                )
                TextToSpeech._pyttsx3_once(text)

            except Exception as e:
                err = str(e).lower()
                # 402 = free plan cannot use library voices
                # 429 = rate limit / quota exhausted
                _payment_hit = any(x in err for x in [
                    "402", "payment_required", "paid_plan", "paid plan",
                    "upgrade", "quota", "limit", "credits", "429",
                ])
                if _payment_hit:
                    log.warning(
                        "ElevenLabs unavailable (quota/payment) — "
                        "switching to pyttsx3 for this session"
                    )
                    # Permanently swap so future sentences skip ElevenLabs
                    _pyttsx3_fn = TextToSpeech._make_pyttsx3_static()
                    _speak_chunk_holder[0] = _pyttsx3_fn
                    _pyttsx3_fn(text)
                else:
                    raise

        # Mutable holder so the permanent-swap works inside the closure
        _speak_chunk_holder = [_speak]
        def _speak_dispatch(text: str):
            _speak_chunk_holder[0](text)

        return _speak_dispatch

    def _make_pyttsx3(self) -> Callable[[str], None]:
        return TextToSpeech._make_pyttsx3_static()

    @staticmethod
    def _make_pyttsx3_static() -> Callable[[str], None]:
        # pyttsx3 is NOT thread-safe — engine must be created, used,
        # and stopped all within the same thread. We use a thread-local
        # engine instance to avoid cross-thread deadlocks.
        import threading
        _local = threading.local()

        def _speak(text: str):
            import pyttsx3
            if not hasattr(_local, "engine") or _local.engine is None:
                _local.engine = pyttsx3.init()
                _local.engine.setProperty("rate", 145)
                _local.engine.setProperty("volume", 1.0)
                voices = _local.engine.getProperty("voices")
                preferred = ["zira", "aria", "jenny", "hazel", "susan", "david", "mark"]
                for pref in preferred:
                    for voice in voices:
                        if pref in voice.name.lower():
                            _local.engine.setProperty("voice", voice.id)
                            log.info(f"pyttsx3 voice selected: {voice.name}")
                            break
                    else:
                        continue
                    break
                log.info("pyttsx3 TTS ready (thread-local).")

            try:
                _local.engine.say(text)
                _local.engine.runAndWait()
            except RuntimeError:
                # Engine was stopped from this thread — reinit next call
                try:
                    _local.engine.stop()
                except Exception:
                    pass
                _local.engine = None

        return _speak

    def _make_coqui(self) -> Callable[[str], None]:
        try:
            from TTS.api import TTS as CoquiTTS
        except ImportError:
            log.warning("Coqui not installed — using pyttsx3")
            return self._make_pyttsx3()

        model = cfg["tts"].get("coqui_model", "tts_models/en/ljspeech/tacotron2-DDC")
        tts = CoquiTTS(model_name=model)

        def _speak(text: str):
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                path = f.name
            try:
                tts.tts_to_file(text=text, file_path=path)
                _play_wav(path)
            finally:
                try:
                    os.unlink(path)
                except OSError:
                    pass

        return _speak

    def _fallback_speak(self, text: str):
        try:
            TextToSpeech._pyttsx3_once(text)
        except Exception as e:
            log.error(f"Fallback TTS also failed: {e}")

    @staticmethod
    def _pyttsx3_once(text: str):
        try:
            import pyttsx3

            engine = pyttsx3.init()
            engine.setProperty("rate", 145)
            engine.setProperty("volume", 1.0)
            engine.say(text)
            engine.runAndWait()
            engine.stop()
        except Exception as ex:
            log.error(f"pyttsx3_once failed: {ex}")


def _play_wav(path: str):
    import sys

    if sys.platform == "darwin":
        subprocess.run(["afplay", path], check=True)
    elif sys.platform == "linux":
        subprocess.run(["aplay", path], check=True)
    elif sys.platform == "win32":
        import winsound

        winsound.PlaySound(path, winsound.SND_FILENAME)


def _collect_audio(audio_source) -> bytes:
    """
    Collect bytes from either a raw bytes object, an iterable of chunks,
    or a generator (as returned by ElevenLabs convert / generate).
    """
    if isinstance(audio_source, bytes):
        return audio_source
    chunks = []
    for chunk in audio_source:
        if isinstance(chunk, bytes):
            chunks.append(chunk)
    return b"".join(chunks)


def _play_mp3_bytes(mp3_bytes: bytes):
    """
    Play MP3 audio bytes without depending on elevenlabs.play (which is a
    module in SDK ≥1.0, not a function).  Tries pydub → mpg123/ffplay →
    tempfile+winsound fallback.
    """
    if not mp3_bytes:
        return

    # Option 1: pydub (pip install pydub) — cross-platform, works great
    try:
        from pydub import AudioSegment
        from pydub.playback import play as pydub_play
        import io
        seg = AudioSegment.from_mp3(io.BytesIO(mp3_bytes))
        pydub_play(seg)
        return
    except Exception:
        pass

    # Option 2: write temp file + system player
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
        f.write(mp3_bytes)
        mp3_path = f.name
    try:
        import sys
        if sys.platform == "win32":
            # Use Windows Media Player via PowerShell (reliable, no extra deps)
            subprocess.run(
                ["powershell", "-c",
                 f"(New-Object Media.SoundPlayer).PlaySync();"
                 f"Add-Type -AssemblyName presentationCore;"
                 f"$mp = New-Object System.Windows.Media.MediaPlayer;"
                 f"$mp.Open([System.Uri]'{mp3_path}');"
                 f"$mp.Play(); Start-Sleep -s 5; $mp.Stop()"],
                timeout=30, capture_output=True
            )
        elif sys.platform == "darwin":
            subprocess.run(["afplay", mp3_path], check=True)
        else:
            # Linux: try mpg123, then ffplay
            for player in ["mpg123", "ffplay"]:
                try:
                    flags = ["-nodisp", "-autoexit"] if player == "ffplay" else []
                    subprocess.run([player] + flags + [mp3_path],
                                   check=True, capture_output=True)
                    break
                except (FileNotFoundError, subprocess.CalledProcessError):
                    continue
    finally:
        try:
            os.unlink(mp3_path)
        except OSError:
            pass


def _stream_mp3(audio_stream):
    """
    Stream MP3 chunks from ElevenLabs convert_as_stream without depending on
    elevenlabs.stream (module in SDK ≥1.0).  Collects all chunks then plays.
    """
    _play_mp3_bytes(_collect_audio(audio_stream))
