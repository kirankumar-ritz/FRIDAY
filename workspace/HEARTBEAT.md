# HEARTBEAT.md — Proactive Agent Schedule
# =========================================
# Define background tasks here in plain English.
# The proactive agent reads this file and runs each job on schedule.
# Hot-reloads within 5 seconds — no restart needed.
# No coding required — just describe what you want Friday to do.

## Format

```
### job_name
- schedule: HH:MM        (daily at that time)
- schedule: */N           (every N minutes)
- schedule: weekdays      (Mon-Fri at 08:00)
- task: plain English description of what to do
- output: voice | telegram | discord | silent
- enabled: true | false
```

---

## Active Jobs

### morning_briefing
- schedule: 08:00
- task: Give me a morning briefing — today's weather, top 3 news headlines, and anything relevant from my memory
- output: voice
- enabled: true

### battery_watch
- schedule: */5
- task: Check battery level. If below 20% and not charging, warn me immediately
- output: voice
- enabled: true

### memory_consolidate
- schedule: 03:00
- task: Consolidate and summarise old memory entries to keep the database lean
- output: silent
- enabled: true

---

## Example Jobs (disabled — set enabled: true to activate)

### afternoon_focus
- schedule: 14:00
- task: Check if I have any pending tasks in memory. If yes, read them out. If not, suggest a focus session.
- output: voice
- enabled: false

### news_digest
- schedule: 12:00
- task: Fetch the top 5 news headlines and summarise them in 3 sentences
- output: telegram
- enabled: false

### weekly_review
- schedule: 18:00
- task: Every Friday, summarise what I've worked on this week based on my memory entries
- output: voice
- enabled: false

### hydration_reminder
- schedule: */30
- task: Remind me to drink water. Keep it short and vary the message each time
- output: voice
- enabled: false

### system_health_check
- schedule: */60
- task: Check CPU, RAM, and disk usage. Only alert me if anything is critically high (CPU > 90%, RAM > 85%, disk > 95%)
- output: voice
- enabled: false
