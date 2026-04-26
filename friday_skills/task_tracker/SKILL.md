---
name: task_tracker
description: Remember and track tasks, todos, and follow-ups persistently
requires_bins: []
requires_env: []
tags: [productivity, tasks]
enabled: true
---

## Task Tracker Skill
When asked to remember tasks, todos, or follow-ups:
- Store each task: memory_set {key: "task:<description>", value: "<description>", topic: "task"}
- List pending tasks: memory_recall {query: "task"}
- Mark done: memory_forget {key: "task:<description>"}

Trigger phrases: "remember to call", "add to my list", "what tasks do I have", "what's pending", "mark that done"
