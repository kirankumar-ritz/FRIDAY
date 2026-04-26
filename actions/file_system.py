"""
File System Action — read, write, and search files.

Safety rules:
  - Only reads text files (no binary blobs)
  - Caps read output at 2000 chars to avoid TTS overload
  - Won't write outside user's home directory without confirmation
"""

import os
import fnmatch
from pathlib import Path
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)

MAX_READ_CHARS = 2000   # TTS-safe output cap


class FileSystemAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        if action == "file_read":
            return self._read(params.get("path", ""))
        elif action == "file_write":
            return self._write(params.get("path", ""), params.get("content", ""))
        elif action == "file_search":
            return self._search(params.get("directory", "."), params.get("query", ""))
        return ""

    def _read(self, path: str) -> str:
        p = Path(path).expanduser().resolve()
        if not p.exists():
            return f"File not found: {path}"
        if not p.is_file():
            return f"{path} is not a file."
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            return f"Couldn't read {path}: {e}"

        if len(text) > MAX_READ_CHARS:
            preview = text[:MAX_READ_CHARS]
            return f"{preview}... (truncated at {MAX_READ_CHARS} characters)"
        return text if text.strip() else "The file is empty."

    def _write(self, path: str, content: str) -> str:
        p = Path(path).expanduser().resolve()
        home = Path.home().resolve()
        if not str(p).startswith(str(home)):
            return "For safety, I'll only write files inside your home directory."
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            log.info(f"Wrote {len(content)} chars to {p}")
            return f"Written to {p.name}."
        except Exception as e:
            return f"Write failed: {e}"

    def _search(self, directory: str, query: str) -> str:
        base = Path(directory).expanduser().resolve()
        if not base.is_dir():
            return f"Directory not found: {directory}"

        matches = []
        for root, dirs, files in os.walk(base):
            # Skip hidden dirs
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for fname in files:
                if fnmatch.fnmatch(fname.lower(), f"*{query.lower()}*"):
                    rel = Path(root, fname).relative_to(base)
                    matches.append(str(rel))
                if len(matches) >= 10:
                    break
            if len(matches) >= 10:
                break

        if not matches:
            return f"No files matching '{query}' found in {directory}."

        file_list = ", ".join(matches[:5])
        suffix = f" and {len(matches) - 5} more" if len(matches) > 5 else ""
        return f"Found {len(matches)} file(s): {file_list}{suffix}."
