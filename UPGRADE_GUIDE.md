# Friday v7 → v8 Upgrade Guide
**OpenClaw-Inspired Architecture · 3 Core Upgrades + Skills + Cron**

---

## What Changed (Quick Reference)

| Feature | v7 | v8 |
|---|---|---|
| Interface | Voice only | Voice + Text Chat (Ctrl+Shift+F) |
| Memory | 6-turn RAM window + memory.json | SQLite DB — unlimited, persistent 24/7 |
| Memory search | None | Keyword search injected before every LLM call |
| LLM models | Groq, Gemini, Claude, Ollama | + DeepSeek v3/R1, GPT-4o, Mistral |
| Proactive | Morning briefing + battery | Full cron scheduler + heartbeat daemon |
| Skills/Actions | 16 hardcoded Python modules | 16 modules + SKILL.md hot-reload + self-write |
| Extensibility | Add Python file + register | Say "create a skill that..." and Friday does it |
| Latency | ~1.4–1.8s voice end-to-end | Same voice latency + async text channel |
| Security | Local only, zero external surface | Same (local only — no OpenClaw network exposure) |

---

## Upgrade 1 — Dual Interface (Voice + Text Chat)

### New files
- `chat_interface.py` — floating tkinter text chat window
- `core/io_router.py` — InputRouter + OutputRouter classes

### How it works
```
Voice mic  ─┐                              ┌─ TTS speak
             ├─► InputRouter ─► pipeline ─►│
Text chat  ─┘   (new class)   (unchanged) └─ Chat reply  (OutputRouter)
```

### Toggle
- Default mode: **voice** (config.yaml → `interface.default: voice`)
- Press **Ctrl+Shift+F** to switch to text chat window
- Set `interface.default: text` to start in text mode
- Set `interface.default: both` to speak AND show replies in chat

### Config
```yaml
interface:
  default: "voice"          # voice | text | both
  toggle_hotkey: "ctrl+shift+f"
  text_mode_also_speaks: false
```

---

## Upgrade 2 — Expanded LLM Support

### New models in config.yaml
```yaml
# DeepSeek v3 / R1 (ADD)
llm:
  provider: "deepseek"
  model: "deepseek-chat"          # or "deepseek-reasoner" for R1
  base_url: "https://api.deepseek.com/v1"

# GPT-4o mini / full (ADD)
llm:
  provider: "openai"
  model: "gpt-4o-mini"            # or "gpt-4o"

# Mistral (API or local Ollama)
llm:
  provider: "mistral"
  model: "mistral-large-latest"
  base_url: "https://api.mistral.ai/v1"
```

### Launcher dropdown (unchanged)
The existing `launcher.py` dropdown already writes config.yaml on save.
The engine hot-reloads LLM on the next session start (same as v7).

### Required .env keys
```
DEEPSEEK_API_KEY=...     # platform.deepseek.com
MISTRAL_API_KEY=...      # console.mistral.ai
# GPT-4o uses existing OPENAI_API_KEY
```

---

## Upgrade 3 — Persistent 24/7 Memory (SQLite)

### Architecture change
```
v7:  memory.json (name + 5 facts, wipes on restart)
v8:  friday_memory.db (SQLite, unlimited entries)
       ├── key / value / topic / source_tag
       ├── timestamp / access_count
       ├── keyword search before every LLM call
       └── nightly summariser at 03:00 AM
```

### Migration
On first launch, v8 automatically reads `memory.json` and imports all
entries into SQLite. The old file is renamed to `memory.json.bak`.

### How memory flows now
```
User says anything
    ↓
auto_extract_and_store()      ← scans message for facts ("my name is X", "I prefer Y")
    ↓
memory.recall(user_text)      ← keyword search — finds relevant past memories
    ↓
LLM system prompt             ← injected with "--- Persistent Memory ---" block
    ↓
LLM responds with context
    ↓
memory_set action (if triggered) ← explicit store via voice/text command
```

### New voice commands
- `"What do you remember about my work?"` → `memory_recall {query: "work"}`
- `"How much do you remember?"` → `memory_stats`
- `"Forget my email address"` → `memory_forget {key: "email"}`
- `"Remember that I prefer dark mode"` → `memory_set {key: "preference", value: "dark mode"}`

### Nightly summariser
Runs at 03:00 AM. Entries older than 30 days with zero access get compacted
into a single summary entry, keeping the DB lean forever.

---

## OpenClaw Extra 1 — SKILL.md System (Self-Improving)

### What it is
Skills are Markdown files in `friday_skills/<name>/SKILL.md`.
Friday reads them at startup and hot-reloads when files change (every 5s).
The LLM sees an XML block of available skills in every system prompt.

### SKILL.md format
```markdown
---
name: my_skill
description: What this skill does in one sentence
requires_bins: []
requires_env: [MY_API_KEY]
tags: [productivity, web]
enabled: true
---

## Instructions
When asked to do X:
1. Use action Y with params Z
2. Return the result as plain English
```

### Bundled starter skills (auto-written on first run)
- `web_reader` — fetch and summarise any URL
- `daily_summary` — personalised end-of-day recap using memory + news
- `task_tracker` — remember and track todos via persistent memory
- `code_helper` — run shell commands and explain output

### Self-writing (Friday creates skills mid-conversation)
```
You: "Create a skill that checks my GitHub notifications every hour"
Friday: "Skill 'github_notifier' created and loaded. I can now check your GitHub notifications."
```
The new SKILL.md is written to `friday_skills/github_notifier/SKILL.md`
and hot-reloaded within 5 seconds — no restart needed.

### Voice commands
- `"What skills do you have?"` → lists all eligible skills
- `"Create a skill that..."` → writes new SKILL.md + hot-reloads
- `"Run the web_reader skill"` → invokes skill

---

## OpenClaw Extra 2 — Cron Scheduler & Heartbeat Daemon

### Replaces old proactive.py
The simple `proactive.py` scheduler is replaced by `core/cron_scheduler.py`.
All existing behaviour (morning briefing, battery alerts) is preserved as default cron jobs.

### Schedule formats
```yaml
cron:
  jobs:
    - name: morning_briefing
      schedule: "08:00"      # HH:MM — fires daily at this time
    - name: battery_check
      schedule: "*/5"        # */N — fires every N minutes
    - name: news_digest
      schedule: "12:00"
      action: get_news
```

### Heartbeat daemon
Fires every N minutes (default: 5). Used for memory consolidation,
health checks, and future proactive nudges.

### Dynamic job creation from voice
```
You: "Remind me to drink water every 30 minutes"
Friday: "Done — I'll remind you to drink water every 30 minutes."
```
Creates `cron_add {name: "drink_water", schedule: "*/30", task: "..."}`.

---

## File Map (v7 → v8)

```
New files:
  chat_interface.py          Upgrade 1: text chat window
  core/io_router.py          Upgrade 1: InputRouter + OutputRouter
  core/memory_db.py          Upgrade 3: SQLite memory engine
  core/skills_engine.py      OpenClaw: SKILL.md system
  core/cron_scheduler.py     OpenClaw: cron + heartbeat daemon
  friday_skills/             Skills directory (auto-created)
    web_reader/SKILL.md
    daily_summary/SKILL.md
    task_tracker/SKILL.md
    code_helper/SKILL.md

Modified files:
  main.py                    Wires all v8 components; same pipeline
  core/llm.py                +memory injection, +skills prompt block
  core/executor.py           +skill_* and cron_* action dispatch
  actions/memory.py          SQLite-backed (was JSON-backed)
  config.yaml                +memory, +cron, +skills, +interface sections
  requirements.txt           No new deps (sqlite3 is stdlib)

Untouched files (exactly as-is):
  core/wake_word.py          Wake word engine (openWakeWord)
  core/stt.py *              Whisper pipeline (*+singleton ref only)
  core/tts.py                ElevenLabs / pyttsx3
  core/router.py             Fast-path rule router
  core/context.py            Sliding context window
  core/intent.py             Intent classifier
  core/tool_registry.py      Tool registry
  actions/*.py (all 16)      All action modules
  mcp_server.py              MCP server
  dashboard.py               Web dashboard
  tray.py                    System tray
  launcher.py                GUI launcher
  workflows/engine.py        Workflow engine
  utils/*                    Utilities
```

---

## Quick Start After Upgrade

1. **No new pip installs needed** — sqlite3 is Python stdlib
2. **Run as before**: `python main.py` or `START_ENGINE.bat`
3. **Memory migration**: automatic on first run (memory.json → SQLite)
4. **Skills**: `friday_skills/` directory auto-created with 4 starter skills
5. **Text chat**: press Ctrl+Shift+F to open the text window

---

*"All 3 upgrades are additive — existing files are extended, not rewritten."*
