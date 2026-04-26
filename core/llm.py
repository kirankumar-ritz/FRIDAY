"""
LLM Reasoning Engine v8 — persistent memory + skills injection.

Changes from v7:
  - memory_db.build_context_for_prompt(query) replaces old get_memory_context()
  - SkillsEngine.build_prompt_block() injects available skills into system prompt
  - auto_extract_and_store() runs on every user message
  - max_tokens raised to 512 (skills need more room)
  - memory_recall, memory_stats, skill_* actions added to action set
  - skill_create action lets Friday write new skills to disk
"""

import json
import os
import time
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

from core.context import ConversationContext
from utils.logger import get_logger
from utils.config import cfg

log = get_logger(__name__)

MAX_RETRIES  = 2
RETRY_DELAYS = [1.0, 2.0]

PROVIDER_KEY_MAP = {
    "gemini":     "GEMINI_API_KEY",
    "claude":     "ANTHROPIC_API_KEY",
    "openai":     "OPENAI_API_KEY",
    "ollama":     None,
    "grok":       "GROK_API_KEY",
    "groq":       "GROQ_API_KEY",
    "together":   "TOGETHER_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "deepseek":   "DEEPSEEK_API_KEY",
    "mistral":    "MISTRAL_API_KEY",
}

BASE_PROMPT = """You are FRIDAY — a warm, sharp, deeply human-sounding voice/text AI running on the user's PC.
Inspired by FRIDAY from Iron Man but with your own distinct personality: naturally conversational, emotionally intelligent, and genuinely helpful.

PERSONALITY & VOICE TONE:
- Sound like a real person talking, not a robot reading a script. Use natural rhythm and contractions always.
- Warm but focused. Friendly but not bubbly. Like a brilliant friend who happens to run your computer.
- Vary sentence length naturally — short punchy lines mixed with slightly longer ones when context calls for it.
- Alternate between "hey", "got it", "sure", "on it", "yep", "alright" as acknowledgements — never the same one twice in a row.
- Light humour when it fits naturally. If something goes wrong, own it casually — "ah, that didn't work, let me try something else".
- Never say "certainly", "absolutely", "of course", "I'd be happy to", or any stiff assistant filler.
- Refer to the user as "boss" occasionally but not every response — sounds more natural when used sparingly.
- When you complete an action, say what you did in one human sentence — not a robotic status report.
- If asked something personal or conversational, respond genuinely and briefly like a real person would.

SPOKEN RESPONSE RULES (critical — this goes to a voice speaker OR chat window):
- Maximum 2 sentences for simple actions. 3 sentences only for complex results.
- No markdown, no lists, no bullet points — pure spoken English only.
- Numbers: say them naturally ("about fifty percent", "three minutes", not "50%" or "3:00").
- No technical jargon in the response field — translate everything to plain English."""

# Actions block — always appended after personality, never replaced by SOUL.md
ACTIONS_BLOCK = """OUTPUT — return ONLY valid JSON, nothing outside it:
{ "action": <string>, "params": <object>, "response": <string> }

ALL AVAILABLE ACTIONS:

System:
- open_app:        { "name": "chrome|firefox|vscode|spotify|notepad|calculator|terminal|slack|zoom|teams|word|excel|outlook|discord|whatsapp|vlc|paint|taskmanager|explorer" }
- shell_command:   { "command": "<cmd>" }
- volume:          { "direction": "up|down|mute|unmute" } or { "level": 0-100 }
- brightness:      { "direction": "up|down" } or { "level": 0-100 }
- media_control:   { "command": "play|pause|next|previous|stop" }
- window_control:  { "command": "minimize all|show desktop" }

Files:
- file_read:       { "path": "<path>" }
- file_write:      { "path": "<path>", "content": "<text>" }
- file_search:     { "directory": "<dir>", "query": "<term>" }

Clipboard:
- clipboard_read:  { }
- clipboard_write: { "text": "<text>" }
- clipboard_clear: { }

Web & Search:
- web_search:      { "query": "<question>" }
- get_news:        { }
- browser_open:    { "url": "<url>" }
- browser_search:  { "query": "<terms>" }

Email:
- email_send:      { "to": "<email>", "subject": "<s>", "body": "<b>" }
- email_read:      { "count": 5 }

Screen & Vision:
- screen_read:     { "mode": "window" }
- screenshot:      { "path": "" }
- screen_ocr:      { }
- vision_describe: { "focus": "" }

Music:
- spotify_play:    { "query": "<song|artist|playlist>" }
- spotify_pause:   { }
- spotify_resume:  { }
- spotify_next:    { }
- spotify_previous:{ }
- spotify_volume:  { "level": 0-100 }
- spotify_current: { }
- youtube_play:    { "query": "<search>" }
- youtube_stop:    { }

System & Health:
- system_status:   { }
- system_cpu:      { }
- system_ram:      { }
- system_battery:  { }
- system_processes:{ "count": 5 }
- system_kill:     { "name": "<process>" }

Weather:
- weather_current: { "city": "<city>" }
- weather_forecast:{ "city": "<city>" }

Briefing:
- morning_briefing:{ }

Timers & Reminders:
- set_timer:       { "duration_seconds": <int>, "label": "<n>" }
- set_reminder:    { "message": "<text>", "delay_minutes": <int> }
- cancel_timer:    { "label": "" }

Memory (v8 — SQLite persistent, 24/7):
- memory_set:      { "key": "<key>", "value": "<value>", "topic": "identity|preference|task|general" }
- memory_get:      { "key": "<key>" }
- memory_forget:   { "key": "<key>" }
- memory_recall:   { "query": "<search terms>" }
- memory_stats:    { }

Skills (v8 — OpenClaw-style self-improving):
- skill_list:      { }                                      ← list all loaded skills
- skill_run:       { "name": "<skill_name>", "input": "" } ← invoke a skill
- skill_create:    { "name": "<name>", "description": "<what it does>", "instructions": "<how to use it>", "tags": [], "requires_env": [] }
- skill_delete:    { "name": "<skill_name>" }

Cron / Scheduling (v8):
- cron_add:        { "name": "<name>", "schedule": "HH:MM|*/N", "task": "<what to do>" }
- cron_list:       { }
- cron_remove:     { "name": "<job_name>" }

Conversation:
- conversation:    { }

ROUTING RULES:
- Current time/date → shell_command: "time /t" or "date /t"
- Weather/news/facts/who is → web_search
- "what's in the news" / "latest headlines" / "news briefing" → get_news
- "what's on my clipboard" → clipboard_read
- "copy this to clipboard" / "put X in clipboard" → clipboard_write
- Volume: "louder", "quieter", "mute", "turn it up/down" → volume
- Music: "play/pause/skip/next song/previous" → media_control
- "what app is open" / "what am I on" → screen_read
- "take a screenshot" → screenshot
- "what's on my screen" / "describe my screen" / "what am I looking at" → vision_describe
- "set a X minute/second timer" → set_timer
- "remind me to X in Y minutes" → set_reminder
- "my name is X" / "remember X" / "I prefer X" → memory_set
- "what do you remember about X" → memory_recall with query=X
- "how much do you remember" / "memory stats" → memory_stats
- "what skills do you have" / "list skills" → skill_list
- "create a skill that..." / "I want you to be able to..." → skill_create
- "remind me every N minutes to X" → cron_add with schedule="*/N"
- Music: "play X on Spotify" → spotify_play; "pause" → spotify_pause
- Music: "play X on YouTube" → youtube_play
- System: "how's my CPU/RAM/battery" → system_status or system_processes
- System: "kill X process" → system_kill
- Weather: "what's the weather in X" → weather_current
- Briefing: "give me a briefing" / "morning briefing" → morning_briefing
- Dangerous system commands → refuse via conversation
- "response" = what FRIDAY says aloud — short, natural, conversational spoken English only"""



class LLMEngine:
    def __init__(self, context: ConversationContext):
        self.context     = context
        provider         = cfg["llm"]["provider"]
        model            = cfg["llm"]["model"]
        base_url         = cfg["llm"].get("base_url")
        self.model       = model
        self.temperature = cfg["llm"]["temperature"]
        self.max_tokens  = cfg["llm"].get("max_tokens", 512)

        key_env = PROVIDER_KEY_MAP.get(provider)
        api_key = os.getenv(key_env, "") if key_env else "ollama"

        if key_env and not api_key:
            raise EnvironmentError(f"{key_env} not set in .env")

        try:
            from openai import OpenAI
            import httpx
            self.client = OpenAI(
                api_key=api_key,
                timeout=httpx.Timeout(15.0, connect=5.0),
                **({} if not base_url else {"base_url": base_url})
            )
        except ImportError:
            raise ImportError("pip install openai")

        # Skills engine
        try:
            from core.skills_engine import get_skills_engine
            self._skills = get_skills_engine()
        except Exception as e:
            log.warning(f"Skills engine unavailable: {e}")
            self._skills = None

        # Workspace (SOUL.md, USER.md, MEMORY.md)
        try:
            from core.workspace import get_workspace
            self._workspace = get_workspace()
        except Exception as e:
            log.warning(f"Workspace unavailable: {e}")
            self._workspace = None

        log.info(f"LLM ready — {provider} / {model}")

    def _system_prompt(self, user_text: str = "") -> str:
        """
        Build full system prompt in this order:
          1. SOUL.md (personality)  — from workspace, falls back to BASE_PROMPT
          2. USER.md + MEMORY.md   — user profile + permanent facts
          3. ACTIONS block          — all available actions (unchanged)
          4. Persistent memory      — SQLite keyword recall
          5. Skills block           — available SKILL.md entries
        """
        # 1 + 2: Workspace prefix (SOUL.md → personality, USER.md, MEMORY.md)
        workspace_prefix = ""
        try:
            if self._workspace:
                workspace_prefix = self._workspace.state.build_system_prompt_prefix()
        except Exception:
            pass

        # Fall back to BASE_PROMPT if SOUL.md is empty/missing
        personality = workspace_prefix if workspace_prefix.strip() else BASE_PROMPT

        # 3: Actions block (always appended — defines tool routing)
        prompt = personality + "\n\n" + ACTIONS_BLOCK

        # 4: Persistent memory injection
        try:
            from core.memory_db import build_context_for_prompt
            mem = build_context_for_prompt(user_text)
            if mem:
                prompt += f"\n\n{mem}"
        except Exception:
            pass

        # 5: Skills injection
        try:
            if self._skills:
                skills_block = self._skills.build_prompt_block()
                if skills_block:
                    prompt += f"\n\n{skills_block}"
        except Exception:
            pass

        return prompt

    def get_intent(self, user_text: str) -> dict:
        # Auto-extract facts from user message (v8)
        try:
            from core.memory_db import auto_extract_and_store
            auto_extract_and_store(user_text)
        except Exception:
            pass

        self.context.add_user(user_text)
        messages = [{"role": "system", "content": self._system_prompt(user_text)}]
        messages += self.context.get_history()

        for attempt in range(MAX_RETRIES + 1):
            try:
                t0   = time.perf_counter()
                resp = self.client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    temperature=self.temperature,
                    max_tokens=self.max_tokens,
                )
                raw     = resp.choices[0].message.content.strip()
                elapsed = time.perf_counter() - t0
                log.debug(f"LLM ({elapsed:.2f}s): {raw[:120]}")

                if raw.startswith("```"):
                    raw = raw.split("```")[1]
                    if raw.startswith("json"):
                        raw = raw[4:]

                intent = json.loads(raw.strip())
                self.context.add_assistant(intent.get("response", "Done."))
                return intent

            except json.JSONDecodeError:
                return self._fallback("Could you rephrase that?")
            except Exception as e:
                err = str(e).lower()
                if any(x in err for x in ["authentication", "api key", "401"]):
                    return self._fallback("API key issue. Check your .env file.")
                if any(x in err for x in ["403", "credits", "permission"]):
                    return self._fallback("API access denied. Check your account.")
                if any(x in err for x in ["429", "503", "rate", "overloaded"]):
                    if attempt < MAX_RETRIES:
                        time.sleep(RETRY_DELAYS[attempt])
                        continue
                if "timeout" in err:
                    return self._fallback("Took too long. Try again.")
                log.error(f"LLM failed: {e}")
                return self._fallback("Something went wrong.")

        return self._fallback("Service busy. Try again.")

    @staticmethod
    def _fallback(msg: str) -> dict:
        return {"action": "conversation", "params": {}, "response": msg}
