---
name: daily_summary
description: Personalised end-of-day recap combining memory and news
requires_bins: []
requires_env: []
tags: [productivity, briefing]
enabled: true
---

## Daily Summary Skill
When asked for a daily summary, end-of-day recap, or "what happened today":
1. Call memory_recall with query "today tasks work" to pull relevant memories
2. Call get_news to fetch today's headlines
3. Combine into a 3-sentence personalised briefing

Trigger phrases: "daily summary", "end of day recap", "what happened today", "wrap up my day"
