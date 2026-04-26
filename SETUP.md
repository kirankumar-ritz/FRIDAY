# FRIDAY v7.0 — Setup Guide
> Do these steps in order. Each one takes 2–5 minutes.

---

## Step 1 — Install Python 3.11+
Download from https://python.org/downloads
During install: tick **"Add Python to PATH"**

Verify:
```
python --version
```
Should say Python 3.11.x or 3.12.x

---

## Step 2 — Unzip and open the folder
Unzip `friday_v7.zip` anywhere (e.g. `C:\Friday\`)
Open a terminal inside that folder:
- Hold Shift + Right-click inside the folder → "Open PowerShell window here"

---

## Step 3 — Create virtual environment
```
python -m venv venv
venv\Scripts\activate
```
Your prompt should now show `(venv)` at the start.

---

## Step 4 — Install all dependencies
```
pip install -r requirements.txt
python -m playwright install chromium
```
This takes 3–5 minutes. Let it finish.

---

## Step 5 — Get your API keys (free tiers work)

| Key | Where to get it | Used for |
|-----|----------------|---------|
| `GROQ_API_KEY` | https://console.groq.com | Brain (LLM) — FREE |
| `ELEVENLABS_API_KEY` | https://elevenlabs.io | Voice output — FREE tier |
| `SARVAM_API_KEY` | https://dashboard.sarvam.ai | Indian-English STT — optional |

---

## Step 6 — Set up your .env file
Copy the example file:
```
copy .env.example .env
```
Open `.env` in Notepad and paste your keys:
```
GROQ_API_KEY=your-groq-key-here
ELEVENLABS_API_KEY=your-elevenlabs-key-here
```
Save and close.

---

## Step 7 — Run FRIDAY
```
python main.py
```
You should see:
```
[ SYS ] Wake word ready — say 'Hey Friday' to trigger
[ SYS ] FRIDAY v7.0 ready
```
Then hear: **"Hey, Friday online. Good to have you back."**

---

## Step 8 — Talk to FRIDAY

**Say "Hey Friday"** to wake Friday up.
The hey_jarvis model handles this phonetically — no custom training needed for basic use.
For a perfect custom "Friday" wake word (~30 min training), see the optional section below.

After the beep / "Yes?" — speak your command:

| Say this | Friday does |
|----------|-----------|
| "Open Chrome" | Opens Chrome |
| "What's in the news" | Live headlines from BBC, CNBC, NYT |
| "Play music" | Plays/resumes Spotify |
| "Take a screenshot" | Saves screenshot to desktop |
| "Read my emails" | Reads last 5 inbox subjects |
| "Set a 10 minute timer" | Countdown + voice alert |
| "Search for Python tutorials" | Opens Google search |
| "What's on my screen" | Reads active window |
| "Volume up" | Increases system volume |
| "Remember my name is [name]" | Stores in memory |

---

## Optional — MCP Server (connect to Claude Desktop)
In a second terminal window:
```
venv\Scripts\activate
python mcp_server.py
```
Then in Claude Desktop config add:
```json
{
  "mcpServers": {
    "friday": { "url": "http://127.0.0.1:8001/sse" }
  }
}
```

---

## Optional — Switch to Sarvam STT (Indian-English)
In `config.yaml` change:
```yaml
stt:
  provider: "sarvam"
```
Add to `.env`:
```
SARVAM_API_KEY=your-sarvam-key-here
```

---

## Optional — Train custom "Friday" wake word
Follow: https://github.com/dscripka/openWakeWord#custom-models
Takes ~30 min. Place the `.onnx` model in the folder and update `config.yaml`:
```yaml
wake_word:
  keyword: "path/to/friday.onnx"
```

---

## Troubleshooting

| Error | Fix |
|-------|-----|
| `GROQ_API_KEY not set` | Open `.env`, paste your Groq key |
| `No module named pyaudio` | Run: `pip install pyaudio` |
| `Wake word failed` | Check mic permissions in Windows Settings → Privacy → Microphone |
| `ElevenLabs quota` | FRIDAY auto-falls back to pyttsx3 (less natural but works) |
| FRIDAY doesn't hear you | Say "Hey Friday" clearly and firmly — increase sensitivity in config.yaml if needed |

---

## Connecting FRIDAY to Claude Desktop via MCP

This lets Claude Desktop control your PC through FRIDAY's 21 tools.

### Step 1 — Start the MCP server
Open a **second terminal** inside the friday folder:
```
venv\Scripts\activate
python mcp_server.py
```
You should see:
```
  FRIDAY MCP Server starting on http://127.0.0.1:8001/sse
```

### Step 2 — Add to Claude Desktop config
Find your Claude Desktop config file:
```
C:\Users\<YourName>\AppData\Roaming\Claude\claude_desktop_config.json
```
Add this inside the `mcpServers` block:
```json
{
  "mcpServers": {
    "friday": {
      "url": "http://127.0.0.1:8001/sse"
    }
  }
}
```
If the file doesn't exist, create it with exactly the above content.

### Step 3 — Restart Claude Desktop
Close and reopen Claude Desktop. You should see FRIDAY's tools listed in the tools panel.

### Step 4 — Test it
In Claude Desktop, type:
> "Open Chrome using Friday"

Claude will call FRIDAY's `open_app` tool and Chrome will open on your PC.

### What Claude Desktop can do through FRIDAY
- Open any app on your PC
- Read and write files
- Take screenshots and read your screen
- Send and read emails
- Search the web and get live news
- Set timers and reminders
- Control volume, media, clipboard
- Run shell commands

### Adding more MCP connectors alongside FRIDAY
You can add Google, Notion, Slack, GitHub etc. as separate entries:
```json
{
  "mcpServers": {
    "friday": { "url": "http://127.0.0.1:8001/sse" },
    "gmail": { "url": "https://gmailmcp.googleapis.com/mcp/v1" },
    "gdrive": { "url": "https://drivemcp.googleapis.com/mcp/v1" }
  }
}
```
Claude Desktop chains them — you can say "read my Gmail and save it to a file using Friday" and it orchestrates both.
