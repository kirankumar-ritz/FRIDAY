# FRIDAY v8 — AI Voice & Chat Assistant

An always-on, voice-first AI assistant with persistent memory, proactive agents, multi-channel support, and a live web dashboard.

---

## Features

- **Always-on voice**: No wake word needed — just speak
- **Multi-LLM**: Groq (free/fast), GPT-4o, Gemini, Claude, DeepSeek, Mistral, Ollama
- **ElevenLabs TTS**: Natural voice responses with pyttsx3 offline fallback
- **Persistent memory**: SQLite-backed with nightly summarisation
- **Agent runtime**: Main, Proactive, and Delegate agents
- **Skills engine**: Hot-reloadable SKILL.md files — Friday can write new skills itself
- **Cron jobs**: HEARTBEAT.md-driven background agents
- **Channels**: Telegram, Discord, WhatsApp (Twilio)
- **Web dashboard**: Live activity at `http://localhost:8080`
- **Text + Voice**: Dual interface — type or speak

---

## Quick Start

### 1. Clone
```bash
git clone https://github.com/YOUR_USERNAME/friday_v8.git
cd friday_v8
```

### 2. Create virtual environment
```bash
python -m venv venv
# Windows:
venv\Scripts\activate
# macOS/Linux:
source venv/bin/activate
```

### 3. Install dependencies
```bash
pip install -r requirements.txt
```

> **Note:** `pydub` requires **ffmpeg** for MP3 playback:
> - Windows: `winget install ffmpeg`
> - macOS: `brew install ffmpeg`
> - Linux: `sudo apt install ffmpeg`

### 4. Set up API keys
```bash
cp .env.example .env
# Edit .env and fill in your keys
```

Minimum: one LLM key (Groq is free at console.groq.com) + ElevenLabs or use `pyttsx3` for offline TTS.

### 5. Edit config.yaml
- `llm.provider: groq` (or openai, gemini, etc.)
- `tts.provider: elevenlabs` (or pyttsx3)
- `wake_word.enabled: false` for always-on mode

### 6. Run
```bash
python main.py
```

Dashboard → http://localhost:8080

---

## Configuration (`config.yaml`)

| Key | Default | Description |
|---|---|---|
| `wake_word.enabled` | `false` | Always-on vs wake-word mode |
| `stt.model` | `small.en` | Whisper model (tiny/base/small/medium) |
| `llm.provider` | `groq` | LLM backend |
| `tts.provider` | `elevenlabs` | TTS (elevenlabs / pyttsx3) |
| `interface.default` | `both` | voice / text / both |
| `dashboard.port` | `8080` | Web dashboard port |

---

## Project Structure

```
friday_v8/
├── main.py              # Entry point
├── config.yaml          # All settings
├── .env.example         # API key template (copy to .env)
├── requirements.txt
├── core/                # STT, TTS, LLM, agents, memory, cron
├── actions/             # 49 built-in action modules
├── friday_skills/       # Hot-reloadable SKILL.md files
├── workspace/           # SOUL.md, HEARTBEAT.md, AGENTS.md, USER.md
└── dashboard.py         # FastAPI live dashboard
```

---

## Channels

**Telegram**: `TELEGRAM_BOT_TOKEN=` in `.env` (get from @BotFather)

**Discord**: `DISCORD_BOT_TOKEN=` in `.env` (discord.com/developers)

**WhatsApp**: Twilio sandbox — `TWILIO_ACCOUNT_SID` + `TWILIO_AUTH_TOKEN` in `.env`

---

## Server Deployment (Linux)

```bash
# Install as systemd service
python daemon_manager.py install
python daemon_manager.py start
python daemon_manager.py status
```

For headless servers: set `tts.provider: pyttsx3` and use Telegram/Discord for interaction.

---

## Whisper Model Sizes

| Model | Size | Notes |
|---|---|---|
| `tiny.en` | 75MB | Fastest, lower accuracy |
| `base.en` | 145MB | Good balance for fast CPUs |
| `small.en` | 465MB | **Default** — best everyday balance |
| `medium.en` | 1.5GB | Best accuracy, slow on CPU |

---

## Bug Fixes (v8.1)

- **TTS**: Fixed `'module' object is not callable` — ElevenLabs SDK ≥1.0 `play`/`stream` are modules, not functions. Now uses direct MP3 playback via pydub/ffmpeg.
- **Cron**: Fixed `NoneType not iterable` — YAML `jobs: null` now handled correctly.
- **Whisper**: Fixed hallucination loop (`I prefer, I prefer...`) — repetition detector discards looping transcripts. Tightened `compression_ratio_threshold`.
- **Startup**: Removed spurious `No chat window wired` warning on boot.

---

## License

MIT
