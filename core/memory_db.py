"""
Friday v8 — Persistent Memory Engine (SQLite)
==============================================
OpenClaw-style 24/7 persistent memory replacing the old memory.json store.

Architecture:
  - SQLite DB at friday_memory.db — unlimited entries, survives restarts
  - Each entry has: key, value, topic, source_tag, timestamp, access_count
  - memory.recall(query) → keyword + topic search before every LLM call
  - memory.store(key, value) → auto-saves new facts post-conversation
  - Nightly summariser compacts old entries (runs at 03:00 AM)
  - Full backwards compat with old memory.json (auto-migrates on first run)
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import datetime
from pathlib import Path
from utils.logger import get_logger

log = get_logger(__name__)

DB_PATH   = Path(__file__).parent.parent / "friday_memory.db"
JSON_PATH = Path(__file__).parent.parent / "memory.json"   # legacy

_lock = threading.Lock()


# ─────────────────────────────────────────────────────────────────────────────
# Schema + connection
# ─────────────────────────────────────────────────────────────────────────────

def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def _init_db():
    with _lock:
        conn = _get_conn()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS memory (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                key          TEXT NOT NULL,
                value        TEXT NOT NULL,
                topic        TEXT DEFAULT 'general',
                source_tag   TEXT DEFAULT 'user',
                timestamp    REAL NOT NULL,
                access_count INTEGER DEFAULT 0
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_key ON memory(key);
            CREATE INDEX IF NOT EXISTS idx_topic ON memory(topic);
            CREATE INDEX IF NOT EXISTS idx_ts    ON memory(timestamp);

            CREATE TABLE IF NOT EXISTS summaries (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                summary   TEXT NOT NULL,
                created   REAL NOT NULL,
                covers_to REAL NOT NULL
            );
        """)
        conn.commit()
        conn.close()
    _migrate_from_json()


def _migrate_from_json():
    """One-time migration from legacy memory.json → SQLite."""
    if not JSON_PATH.exists():
        return
    try:
        data = json.loads(JSON_PATH.read_text(encoding="utf-8"))
        entries = []
        ts = time.time()
        if data.get("name"):
            entries.append(("name", data["name"], "identity", "migration", ts))
        for pref in data.get("preferences", []):
            entries.append((f"preference:{pref}", pref, "preference", "migration", ts))
        for fact in data.get("facts", []):
            key = fact.split(":")[0].strip() if ":" in fact else f"fact_{ts}"
            entries.append((key, fact, "general", "migration", ts))

        if entries:
            conn = _get_conn()
            conn.executemany(
                "INSERT OR IGNORE INTO memory (key, value, topic, source_tag, timestamp) "
                "VALUES (?, ?, ?, ?, ?)",
                entries,
            )
            conn.commit()
            conn.close()
            log.info(f"Migrated {len(entries)} entries from memory.json → SQLite")

        # Rename old file so we don't migrate again
        JSON_PATH.rename(JSON_PATH.with_suffix(".json.bak"))
    except Exception as e:
        log.warning(f"Memory migration skipped: {e}")


# ─────────────────────────────────────────────────────────────────────────────
# Core API
# ─────────────────────────────────────────────────────────────────────────────

def store(key: str, value: str, topic: str = "general", source: str = "user") -> None:
    """Store or update a memory entry."""
    ts = time.time()
    with _lock:
        conn = _get_conn()
        conn.execute(
            """INSERT INTO memory (key, value, topic, source_tag, timestamp)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET
                   value      = excluded.value,
                   topic      = excluded.topic,
                   source_tag = excluded.source_tag,
                   timestamp  = excluded.timestamp""",
            (key, value, topic, source, ts),
        )
        conn.commit()
        conn.close()
    log.debug(f"Memory stored: [{topic}] {key} = {value[:60]}")


def recall(query: str, limit: int = 8) -> list[dict]:
    """
    Keyword search across keys + values.
    Returns a list of dicts, most recent + most accessed first.
    """
    words = [w.lower() for w in re.findall(r'\w+', query) if len(w) > 2]
    if not words:
        return _recent(limit)

    conditions = " OR ".join(
        ["lower(key) LIKE ? OR lower(value) LIKE ?"] * len(words)
    )
    params = []
    for w in words:
        params += [f"%{w}%", f"%{w}%"]

    with _lock:
        conn = _get_conn()
        rows = conn.execute(
            f"""SELECT key, value, topic, source_tag, timestamp, access_count
                FROM memory WHERE {conditions}
                ORDER BY access_count DESC, timestamp DESC
                LIMIT ?""",
            params + [limit],
        ).fetchall()
        # bump access count
        if rows:
            ids_str = ",".join(str(r["key"]) for r in rows)
            conn.execute(
                "UPDATE memory SET access_count = access_count + 1 "
                "WHERE key IN (%s)" % ",".join("?" * len(rows)),
                [r["key"] for r in rows],
            )
            conn.commit()
        conn.close()
    return [dict(r) for r in rows]


def get(key: str) -> str | None:
    """Direct key lookup."""
    with _lock:
        conn = _get_conn()
        row = conn.execute(
            "SELECT value FROM memory WHERE key = ?", (key,)
        ).fetchone()
        conn.close()
    return row["value"] if row else None


def forget(key: str) -> bool:
    """Delete a memory entry by key."""
    with _lock:
        conn = _get_conn()
        cur = conn.execute("DELETE FROM memory WHERE key = ?", (key,))
        conn.commit()
        conn.close()
    return cur.rowcount > 0


def _recent(limit: int) -> list[dict]:
    with _lock:
        conn = _get_conn()
        rows = conn.execute(
            "SELECT key, value, topic, source_tag, timestamp FROM memory "
            "ORDER BY timestamp DESC LIMIT ?", (limit,)
        ).fetchall()
        conn.close()
    return [dict(r) for r in rows]


def all_entries() -> list[dict]:
    with _lock:
        conn = _get_conn()
        rows = conn.execute(
            "SELECT key, value, topic, source_tag, timestamp, access_count "
            "FROM memory ORDER BY timestamp DESC"
        ).fetchall()
        conn.close()
    return [dict(r) for r in rows]


def stats() -> dict:
    with _lock:
        conn = _get_conn()
        count = conn.execute("SELECT COUNT(*) FROM memory").fetchone()[0]
        oldest = conn.execute("SELECT MIN(timestamp) FROM memory").fetchone()[0]
        conn.close()
    return {
        "total_entries": count,
        "oldest_entry": datetime.datetime.fromtimestamp(oldest).strftime("%Y-%m-%d") if oldest else None,
        "db_path": str(DB_PATH),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Context builder — injected into LLM system prompt
# ─────────────────────────────────────────────────────────────────────────────

def build_context_for_prompt(query: str = "") -> str:
    """
    Returns a compact string of relevant memories for injection into the
    LLM system prompt before each call.
    """
    hits = recall(query, limit=10) if query else _recent(8)
    if not hits:
        return ""

    lines = ["--- Persistent Memory (from previous sessions) ---"]
    for h in hits:
        topic = h.get("topic", "general")
        key   = h["key"]
        val   = h["value"]
        # Format nicely
        if key == val or key in val:
            lines.append(f"[{topic}] {val}")
        else:
            lines.append(f"[{topic}] {key}: {val}")
    lines.append("---")
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────────────
# Auto-store facts from LLM response (post-conversation hook)
# ─────────────────────────────────────────────────────────────────────────────

_FACT_PATTERNS = [
    (r"(?:my name is|i(?:'m| am) called)\s+(\w+)", "name", "identity"),
    (r"i(?:'m| am) (\d+)\s+years? old",             "age",  "identity"),
    (r"i(?:'m| am) from\s+(.+?)(?:\.|,|$)",         "location", "identity"),
    (r"i(?:'m| am) (?:a |an )(.+?)(?:\.|,|$)",      "role", "identity"),
    (r"i (?:work at|work for)\s+(.+?)(?:\.|,|$)",   "employer", "identity"),
    (r"i (?:love|like|prefer)\s+(.+?)(?:\.|,|$)",   "preference", "preference"),
    (r"i (?:hate|dislike|don't like)\s+(.+?)(?:\.|,|$)", "dislike", "preference"),
]


def auto_extract_and_store(user_text: str) -> int:
    """
    Scan user message for extractable facts and store them.
    Returns count of facts stored.
    """
    stored = 0
    text   = user_text.lower().strip()
    for pattern, key, topic in _FACT_PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            value = m.group(1).strip().rstrip(".,!")
            if value and len(value) < 100:
                existing = get(key)
                if existing != value:
                    store(key, value, topic=topic, source="auto_extract")
                    stored += 1
    return stored


# ─────────────────────────────────────────────────────────────────────────────
# Nightly summariser (runs at 03:00 AM)
# ─────────────────────────────────────────────────────────────────────────────

_summariser_thread: threading.Thread | None = None


def _summarise_old_entries():
    """
    Keep DB lean: entries older than 30 days with access_count == 0
    get merged into a daily summary entry.
    """
    cutoff = time.time() - (30 * 86400)
    with _lock:
        conn = _get_conn()
        old = conn.execute(
            "SELECT id, key, value FROM memory "
            "WHERE timestamp < ? AND access_count = 0 AND source_tag != 'summary'",
            (cutoff,),
        ).fetchall()

        if not old:
            conn.close()
            return

        summary_text = "; ".join(f"{r['key']}: {r['value']}" for r in old[:50])
        ids = [r["id"] for r in old]

        conn.execute(
            "INSERT INTO memory (key, value, topic, source_tag, timestamp) "
            "VALUES (?, ?, 'summary', 'summary', ?)",
            (f"summary_{int(time.time())}", summary_text, time.time()),
        )
        conn.execute(
            "DELETE FROM memory WHERE id IN (%s)" % ",".join("?" * len(ids)),
            ids,
        )
        conn.commit()
        conn.close()
    log.info(f"Nightly summariser: compacted {len(old)} old entries")


def _summariser_loop():
    last_run_date = None
    while True:
        now  = datetime.datetime.now()
        today = now.date()
        if now.hour == 3 and last_run_date != today:
            last_run_date = today
            try:
                _summarise_old_entries()
            except Exception as e:
                log.error(f"Summariser error: {e}")
        time.sleep(1800)  # check every 30 min


def start_summariser():
    global _summariser_thread
    _summariser_thread = threading.Thread(
        target=_summariser_loop, daemon=True, name="MemorySummariser"
    )
    _summariser_thread.start()
    log.info("Nightly memory summariser started")


# ─────────────────────────────────────────────────────────────────────────────
# Init on import
# ─────────────────────────────────────────────────────────────────────────────
_init_db()
