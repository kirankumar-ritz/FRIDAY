"""
Friday v8 — SKILL.md Engine (OpenClaw-style)
=============================================
Skills are Markdown files in friday_skills/<skill_name>/SKILL.md
The LLM reads the skill descriptions and can invoke them by name.
Friday can also write new skills to disk during conversation (self-improving).

Directory structure:
  friday_skills/
    web_scraper/SKILL.md
    email_summariser/SKILL.md
    code_runner/SKILL.md
    ...

SKILL.md format:
  ---
  name: web_scraper
  description: Scrape any URL and return clean text
  requires_bins: []
  requires_env: []
  tags: [web, scraping]
  ---

  ## Instructions
  To use this skill, run: ...
  (injected verbatim into LLM system prompt when skill is active)
"""

from __future__ import annotations

import os
import re
import time
import threading
import subprocess
import shutil
from pathlib import Path
from typing import Optional
from utils.logger import get_logger

log = get_logger(__name__)

SKILLS_DIR = Path(__file__).parent.parent / "friday_skills"
SKILLS_DIR.mkdir(exist_ok=True)


# ─────────────────────────────────────────────────────────────────────────────
# Skill metadata parser
# ─────────────────────────────────────────────────────────────────────────────

class Skill:
    def __init__(self, path: Path):
        self.path        = path
        self.name        = ""
        self.description = ""
        self.requires_bins: list[str] = []
        self.requires_env:  list[str] = []
        self.tags:          list[str] = []
        self.instructions  = ""
        self.enabled       = True
        self._load(path)

    def _load(self, path: Path):
        try:
            raw  = path.read_text(encoding="utf-8")
            meta, _, body = raw.partition("\n---\n") if raw.startswith("---") else ("", "", raw)

            # Parse frontmatter
            if meta.startswith("---"):
                meta = meta.lstrip("-").strip()
            for line in meta.splitlines():
                line = line.strip()
                if line.startswith("name:"):
                    self.name = line.split(":", 1)[1].strip()
                elif line.startswith("description:"):
                    self.description = line.split(":", 1)[1].strip()
                elif line.startswith("requires_bins:"):
                    raw_list = line.split(":", 1)[1].strip().strip("[]")
                    self.requires_bins = [x.strip() for x in raw_list.split(",") if x.strip()]
                elif line.startswith("requires_env:"):
                    raw_list = line.split(":", 1)[1].strip().strip("[]")
                    self.requires_env = [x.strip() for x in raw_list.split(",") if x.strip()]
                elif line.startswith("tags:"):
                    raw_list = line.split(":", 1)[1].strip().strip("[]")
                    self.tags = [x.strip() for x in raw_list.split(",") if x.strip()]
                elif line.startswith("enabled:"):
                    self.enabled = line.split(":", 1)[1].strip().lower() != "false"

            if not self.name:
                self.name = path.parent.name

            self.instructions = body.strip()
        except Exception as e:
            log.warning(f"Failed to load skill {path}: {e}")
            self.name = path.parent.name

    def is_eligible(self) -> bool:
        """Check if env vars and binaries are present."""
        if not self.enabled:
            return False
        for env_var in self.requires_env:
            if not os.getenv(env_var):
                return False
        for binary in self.requires_bins:
            if not shutil.which(binary):
                return False
        return True

    def to_prompt_snippet(self) -> str:
        """Short description injected into LLM system prompt."""
        return f"[skill:{self.name}] {self.description}"

    def to_full_prompt(self) -> str:
        """Full instructions injected when skill is referenced."""
        return f"=== SKILL: {self.name} ===\n{self.instructions}\n"

    def __repr__(self):
        return f"<Skill {self.name} eligible={self.is_eligible()}>"


# ─────────────────────────────────────────────────────────────────────────────
# Skills Registry
# ─────────────────────────────────────────────────────────────────────────────

class SkillsEngine:
    """
    Loads, watches, and provides skills to the LLM engine.
    Hot-reloads when SKILL.md files change (OpenClaw watcher pattern).
    """

    def __init__(self):
        self._skills:  dict[str, Skill] = {}
        self._lock     = threading.Lock()
        self._last_scan: float = 0
        self._scan()
        self._start_watcher()
        log.info(f"SkillsEngine ready — {len(self._skills)} skills loaded from {SKILLS_DIR}")

    def _scan(self):
        """Scan skills directory and reload changed SKILL.md files."""
        loaded = {}
        for md_path in SKILLS_DIR.rglob("SKILL.md"):
            try:
                skill = Skill(md_path)
                loaded[skill.name] = skill
            except Exception as e:
                log.warning(f"Skill load error {md_path}: {e}")
        with self._lock:
            self._skills = loaded
        self._last_scan = time.time()

    def _start_watcher(self):
        """Background thread watches for SKILL.md changes (250ms debounce)."""
        def _watch():
            while True:
                time.sleep(5)
                try:
                    newest = max(
                        (p.stat().st_mtime for p in SKILLS_DIR.rglob("SKILL.md")),
                        default=0
                    )
                    if newest > self._last_scan:
                        log.info("Skills changed — reloading...")
                        self._scan()
                except Exception:
                    pass

        t = threading.Thread(target=_watch, daemon=True, name="SkillsWatcher")
        t.start()

    def get_eligible(self) -> list[Skill]:
        with self._lock:
            return [s for s in self._skills.values() if s.is_eligible()]

    def get(self, name: str) -> Optional[Skill]:
        with self._lock:
            return self._skills.get(name)

    def list_names(self) -> list[str]:
        with self._lock:
            return list(self._skills.keys())

    def build_prompt_block(self) -> str:
        """
        Returns the XML-style skills list injected into every LLM system prompt.
        Only eligible skills are included.
        """
        eligible = self.get_eligible()
        if not eligible:
            return ""
        lines = ["<available_skills>"]
        for s in eligible:
            lines.append(f"  <skill name='{s.name}'>{s.description}</skill>")
        lines.append("</available_skills>")
        return "\n".join(lines)

    def get_instructions_for(self, skill_name: str) -> str:
        skill = self.get(skill_name)
        return skill.to_full_prompt() if skill else ""

    # ── Self-writing skills (OpenClaw's killer feature) ──────────────────────

    def create_skill(self, name: str, description: str, instructions: str,
                     tags: list[str] | None = None,
                     requires_env: list[str] | None = None) -> str:
        """
        Write a new SKILL.md to disk — called when Friday auto-creates a skill.
        Hot-reloads automatically via the watcher.
        """
        skill_dir = SKILLS_DIR / name
        skill_dir.mkdir(parents=True, exist_ok=True)
        md_path   = skill_dir / "SKILL.md"

        tags_str     = ", ".join(tags or [])
        env_str      = ", ".join(requires_env or [])

        content = f"""---
name: {name}
description: {description}
requires_bins: []
requires_env: [{env_str}]
tags: [{tags_str}]
enabled: true
---

{instructions}
"""
        md_path.write_text(content, encoding="utf-8")
        log.info(f"New skill written: {name} at {md_path}")
        self._scan()   # immediate reload
        return f"Skill '{name}' created and loaded. I can now {description.lower()}."

    def delete_skill(self, name: str) -> str:
        skill_dir = SKILLS_DIR / name
        if skill_dir.exists():
            import shutil as _shutil
            _shutil.rmtree(skill_dir)
            self._scan()
            return f"Skill '{name}' deleted."
        return f"No skill named '{name}' found."


# ─────────────────────────────────────────────────────────────────────────────
# Skill Action Handler (wired into executor)
# ─────────────────────────────────────────────────────────────────────────────

class SkillAction:
    """Handles skill_* actions dispatched from the LLM."""

    def __init__(self, engine: SkillsEngine):
        self._engine = engine

    def execute(self, action: str, params: dict) -> str:
        if action == "skill_run":
            return self._run(params.get("name", ""), params.get("input", ""))
        elif action == "skill_create":
            return self._engine.create_skill(
                name=params.get("name", ""),
                description=params.get("description", ""),
                instructions=params.get("instructions", ""),
                tags=params.get("tags", []),
                requires_env=params.get("requires_env", []),
            )
        elif action == "skill_list":
            return self._list()
        elif action == "skill_delete":
            return self._engine.delete_skill(params.get("name", ""))
        return ""

    def _run(self, name: str, input_text: str) -> str:
        skill = self._engine.get(name)
        if not skill:
            return f"No skill named '{name}'. Try skill_list to see what's available."
        if not skill.is_eligible():
            missing_env = [e for e in skill.requires_env if not os.getenv(e)]
            if missing_env:
                return f"Skill '{name}' needs these env vars: {', '.join(missing_env)}"
            return f"Skill '{name}' can't run — missing required tools."

        # Skills run as LLM-guided instructions, not raw code
        # The instructions are injected into the next LLM call
        return f"Skill '{name}' activated. {skill.description}."

    def _list(self) -> str:
        skills = self._engine.get_eligible()
        if not skills:
            return "No skills loaded yet. I can create new ones if you describe what you need."
        names = [s.name for s in skills]
        return f"Available skills: {', '.join(names)}."


# ─────────────────────────────────────────────────────────────────────────────
# Bundled starter skills (written to disk on first run)
# ─────────────────────────────────────────────────────────────────────────────

BUNDLED_SKILLS = {
    "web_reader": {
        "description": "Fetch and read the content of any URL",
        "tags": ["web", "reading"],
        "requires_env": [],
        "instructions": """
## Web Reader Skill
When asked to read, summarise, or extract content from a URL:
1. Use the browser_open action to navigate to the URL
2. Use screen_ocr to extract visible text
3. Summarise the key points in plain spoken English

Example triggers: "read this page for me", "what does this URL say", "summarise this article"
"""
    },
    "daily_summary": {
        "description": "Generate a personalised daily summary using memory + news",
        "tags": ["productivity", "briefing"],
        "requires_env": [],
        "instructions": """
## Daily Summary Skill
When asked for a daily summary or end-of-day recap:
1. Recall recent memory entries using memory_recall
2. Fetch today's headlines using get_news
3. Synthesise into a 3-sentence personalised briefing

Example triggers: "give me my daily summary", "what happened today", "end of day recap"
"""
    },
    "task_tracker": {
        "description": "Remember and track tasks, todos, and follow-ups",
        "tags": ["productivity", "tasks"],
        "requires_env": [],
        "instructions": """
## Task Tracker Skill
When asked to remember tasks, todos, or follow-ups:
1. Store each task with key "task:<description>" and topic "task"
2. When asked about pending tasks, recall entries with topic "task"
3. When a task is done, forget it with memory_forget

Example triggers: "remember to call John", "what tasks do I have", "mark that done"
"""
    },
    "code_helper": {
        "description": "Run shell commands and explain code output",
        "tags": ["coding", "terminal"],
        "requires_env": [],
        "instructions": """
## Code Helper Skill
When asked to run code, scripts, or terminal commands:
1. Use shell_command to execute
2. Capture stdout/stderr
3. Explain the result in plain English

Example triggers: "run this script", "what does this command do", "execute this"
"""
    },
}


def bootstrap_bundled_skills():
    """Write bundled skills to disk if not already present."""
    engine = SkillsEngine.__new__(SkillsEngine)
    engine._skills = {}
    engine._lock   = threading.Lock()

    for name, meta in BUNDLED_SKILLS.items():
        skill_dir = SKILLS_DIR / name
        md_path   = skill_dir / "SKILL.md"
        if not md_path.exists():
            skill_dir.mkdir(parents=True, exist_ok=True)
            tags_str = ", ".join(meta.get("tags", []))
            env_str  = ", ".join(meta.get("requires_env", []))
            content  = f"""---
name: {name}
description: {meta['description']}
requires_bins: []
requires_env: [{env_str}]
tags: [{tags_str}]
enabled: true
---
{meta['instructions']}
"""
            md_path.write_text(content, encoding="utf-8")
            log.info(f"Bundled skill written: {name}")


# Singleton
_engine: SkillsEngine | None = None

def get_skills_engine() -> SkillsEngine:
    global _engine
    if _engine is None:
        bootstrap_bundled_skills()
        _engine = SkillsEngine()
    return _engine
