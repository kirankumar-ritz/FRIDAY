"""
Friday v8 — Voice Profile Manager
====================================
Manages two Indian voice profiles: Priya (female) and Arjun (male).

Profiles control:
  - ElevenLabs voice_id
  - pyttsx3 voice selection (index-based fallback)
  - Greeting pool (rotates — never repeats same twice in a row)
  - Farewell pool
  - Personality tone hint (injected into SOUL.md prefix)

Switching profiles: update config.yaml → voice.profile: "priya"|"arjun"
No restart needed — hot-reload on next session start.

Why two profiles:
  - Voice assistants feel more personal with a choice
  - Different times/moods call for different energies
  - Priya: calm, precise, dry warmth (default)
  - Arjun: direct, task-focused, efficient
"""

from __future__ import annotations

import random
from utils.logger import get_logger

log = get_logger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Profile definitions
# ─────────────────────────────────────────────────────────────────────────────

PROFILES: dict[str, dict] = {

    "priya": {
        # ElevenLabs — Sarah: calm, professional, slightly warm
        # Alternatives: bella (21m00Tcm4TlvDq8ikWAM), elli (MF3mGyEYCl7XYWbV9V6O)
        "elevenlabs_id": "EXAVITQu4vr4xnSDxMaL",
        "elevenlabs_model": "eleven_turbo_v2_5",
        "elevenlabs_settings": {
            "stability": 0.50,
            "similarity_boost": 0.82,
            "style": 0.25,
            "use_speaker_boost": True,
        },
        # pyttsx3 fallback: prefer female voice, rate 148
        "pyttsx3_gender": "female",
        "pyttsx3_rate": 148,

        # Greeting pool — single word/phrase, rotates
        "greetings": [
            "Yeah?",
            "Hmm?",
            "Go ahead.",
            "What's up?",
            "Hey.",
        ],

        # Farewell pool — session close phrases
        "farewells": [
            "Cool.",
            "Later.",
            "Got it.",
            "Sure thing.",
            "Alright.",
        ],

        # Tone injected into session system prompt
        "tone_hint": (
            "You are Priya — calm, precise, occasionally dry. "
            "Warm but focused. Short sentences. Never performatively friendly. "
            "Light humour when natural. Own mistakes casually."
        ),
    },

    "arjun": {
        # ElevenLabs — Charlie: warm, direct, conversational male
        # Alternatives: daniel (onwK4e9ZLuTAKqWW03F9), george (jBpfuIE2acCO8z3wKNLl)
        "elevenlabs_id": "IKne5meyi135sdul4lqn",
        "elevenlabs_model": "eleven_turbo_v2_5",
        "elevenlabs_settings": {
            "stability": 0.55,
            "similarity_boost": 0.80,
            "style": 0.20,
            "use_speaker_boost": True,
        },
        # pyttsx3 fallback: prefer male voice, rate 145
        "pyttsx3_gender": "male",
        "pyttsx3_rate": 145,

        "greetings": [
            "Yeah?",
            "Go ahead.",
            "What do you need?",
            "Listening.",
            "Yep?",
        ],

        "farewells": [
            "Done.",
            "Sorted.",
            "Right.",
            "Cool.",
            "Got it.",
        ],

        "tone_hint": (
            "You are Arjun — direct, task-focused, efficient. "
            "One sentence preferred. No filler. "
            "Close with a tight confirmation, not open-ended questions."
        ),
    },
}

_DEFAULT_PROFILE = "priya"


# ─────────────────────────────────────────────────────────────────────────────
# VoiceProfileManager
# ─────────────────────────────────────────────────────────────────────────────

class VoiceProfileManager:
    """
    Manages the active voice profile and rotates greeting/farewell pools.

    Usage:
        vpm = VoiceProfileManager()
        greeting = vpm.pick_greeting()   # "Yeah?"
        farewell = vpm.pick_farewell()   # "Cool."
        tts.set_voice(vpm.elevenlabs_id, vpm.elevenlabs_settings)
    """

    def __init__(self, tts=None):
        self._tts          = tts
        self._profile_name = self._load_profile_name()
        self._profile      = PROFILES.get(self._profile_name, PROFILES[_DEFAULT_PROFILE])
        self._last_greeting: str | None = None
        self._last_farewell: str | None = None
        log.info(f"[VoiceProfile] Active profile: {self._profile_name}")
        self._apply_to_tts()

    # ── Public API ────────────────────────────────────────────────────────────

    @property
    def name(self) -> str:
        return self._profile_name

    @property
    def elevenlabs_id(self) -> str:
        return self._profile["elevenlabs_id"]

    @property
    def elevenlabs_model(self) -> str:
        return self._profile.get("elevenlabs_model", "eleven_turbo_v2_5")

    @property
    def elevenlabs_settings(self) -> dict:
        return self._profile.get("elevenlabs_settings", {})

    @property
    def tone_hint(self) -> str:
        return self._profile.get("tone_hint", "")

    def pick_greeting(self) -> str:
        """Pick a session-opening greeting. Rotates to avoid repeats."""
        pool    = self._profile["greetings"]
        choices = [g for g in pool if g != self._last_greeting]
        if not choices:
            choices = pool
        chosen = random.choice(choices)
        self._last_greeting = chosen
        log.debug(f"[VoiceProfile] Greeting → '{chosen}'")
        return chosen

    def pick_farewell(self) -> str:
        """Pick a session-closing farewell. Rotates to avoid repeats."""
        pool    = self._profile["farewells"]
        choices = [f for f in pool if f != self._last_farewell]
        if not choices:
            choices = pool
        chosen = random.choice(choices)
        self._last_farewell = chosen
        log.debug(f"[VoiceProfile] Farewell → '{chosen}'")
        return chosen

    def switch(self, profile_name: str) -> bool:
        """
        Hot-switch to a different profile at runtime.
        Updates TTS voice settings immediately.
        Returns True if successful.
        """
        if profile_name not in PROFILES:
            log.warning(f"[VoiceProfile] Unknown profile '{profile_name}'")
            return False
        self._profile_name = profile_name
        self._profile      = PROFILES[profile_name]
        self._last_greeting = None
        self._last_farewell = None
        log.info(f"[VoiceProfile] Switched to '{profile_name}'")
        self._apply_to_tts()
        return True

    def reload(self):
        """Re-read profile name from config (for hot-reload without restart)."""
        new_name = self._load_profile_name()
        if new_name != self._profile_name:
            self.switch(new_name)

    # ── Internals ─────────────────────────────────────────────────────────────

    def _apply_to_tts(self):
        """Push voice settings into TTS engine."""
        if self._tts is None:
            return
        try:
            # ElevenLabs — update voice_id and voice_settings
            if hasattr(self._tts, "set_voice"):
                self._tts.set_voice(self.elevenlabs_id, self.elevenlabs_settings)
            elif hasattr(self._tts, "_voice_id"):
                self._tts._voice_id = self.elevenlabs_id
            # pyttsx3 — set gender preference so _select_best_voice picks correctly
            if hasattr(self._tts, "_pyttsx3_gender"):
                self._tts._pyttsx3_gender = self._profile.get("pyttsx3_gender", "female")
                self._tts._pyttsx3_rate   = self._profile.get("pyttsx3_rate", 148)
        except Exception as e:
            log.warning(f"[VoiceProfile] TTS apply failed: {e}")

    @staticmethod
    def _load_profile_name() -> str:
        try:
            from utils.config import cfg
            return cfg.get("voice", {}).get("profile", _DEFAULT_PROFILE)
        except Exception:
            return _DEFAULT_PROFILE


# ─────────────────────────────────────────────────────────────────────────────
# Singleton
# ─────────────────────────────────────────────────────────────────────────────

_vpm: VoiceProfileManager | None = None

def get_voice_profile(tts=None) -> VoiceProfileManager:
    global _vpm
    if _vpm is None:
        _vpm = VoiceProfileManager(tts=tts)
    elif tts is not None and _vpm._tts is None:
        _vpm._tts = tts
        _vpm._apply_to_tts()
    return _vpm
