from __future__ import annotations

from typing import Optional
"""
Orion Launcher — GUI to start/stop the Orion engine without using the terminal.

Run this file directly:  python launcher.py
"""

import subprocess
import sys
import os
import threading
import tkinter as tk
from tkinter import scrolledtext, messagebox
from pathlib import Path
import yaml
import re

NOVA_DIR = Path(__file__).parent
ENV_FILE = NOVA_DIR / ".env"
CONFIG_FILE = NOVA_DIR / "config.yaml"

PROVIDERS = {
    "gemini": {
        "env_key": "GEMINI_API_KEY",
        "model": "gemini-2.0-flash",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "key_url": "aistudio.google.com/apikey",
    },
    "claude": {
        "env_key": "ANTHROPIC_API_KEY",
        "model": "claude-haiku-4-5-20251001",
        "base_url": "https://api.anthropic.com/v1/",
        "key_url": "console.anthropic.com",
    },
    "openai": {
        "env_key": "OPENAI_API_KEY",
        "model": "gpt-4o-mini",
        "base_url": "",
        "key_url": "platform.openai.com/api-keys",
    },
    "ollama": {
        "env_key": None,
        "model": "mistral",
        "base_url": "http://localhost:11434/v1/",
        "key_url": None,
    },
}

# ── Colours ────────────────────────────────────────────────────────────
BG       = "#1e1e2e"
SURFACE  = "#2a2a3e"
ACCENT   = "#7c6af7"
GREEN    = "#50fa7b"
RED      = "#ff5555"
YELLOW   = "#f1fa8c"
FG       = "#cdd6f4"
FG_DIM   = "#6c7086"
FONT     = ("Segoe UI", 10)
MONO     = ("Consolas", 9)


def read_env() -> dict:
    """Parse .env file into a dict."""
    env = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                env[k.strip()] = v.strip()
    return env


def write_env(env: dict):
    """Write env dict back to .env, preserving comments."""
    lines = []
    if ENV_FILE.exists():
        existing = ENV_FILE.read_text(encoding="utf-8").splitlines()
        written = set()
        for line in existing:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k = stripped.split("=")[0].strip()
                if k in env:
                    lines.append(f"{k}={env[k]}")
                    written.add(k)
                else:
                    lines.append(line)
            else:
                lines.append(line)
        for k, v in env.items():
            if k not in written:
                lines.append(f"{k}={v}")
    else:
        for k, v in env.items():
            lines.append(f"{k}={v}")
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_config() -> dict:
    with open(CONFIG_FILE, encoding="utf-8") as f:
        return yaml.safe_load(f)


def write_config_llm(provider: str, model: str, base_url: str):
    """Patch only the llm block in config.yaml, leaving everything else intact."""
    text = CONFIG_FILE.read_text(encoding="utf-8")

    new_block = (
        "llm:\n"
        f'  provider: "{provider}"\n'
        f'  model: "{model}"\n'
    )
    if base_url:
        new_block += f'  base_url: "{base_url}"\n'
    else:
        new_block += "  base_url: null\n"
    new_block += (
        "  temperature: 0.2\n"
        "  max_tokens: 512\n"
        "  context_turns: 6\n"
    )

    # Replace the active llm: block (first un-commented one)
    patched = re.sub(
        r"^llm:\n(?:  [^\n]*\n)+",
        new_block,
        text,
        flags=re.MULTILINE,
        count=1,
    )
    CONFIG_FILE.write_text(patched, encoding="utf-8")


class OrionLauncher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Orion Launcher")
        self.configure(bg=BG)
        self.resizable(True, True)
        self.minsize(680, 580)

        self._process: Optional[subprocess.Popen] = None
        self._log_thread: Optional[threading.Thread] = None
        self._running = False

        self._build_ui()
        self._load_settings()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── UI ─────────────────────────────────────────────────────────────
    def _build_ui(self):
        # Header
        hdr = tk.Frame(self, bg=ACCENT, pady=10)
        hdr.pack(fill="x")
        tk.Label(hdr, text="⚡  Orion Launcher", font=("Segoe UI", 14, "bold"),
                 bg=ACCENT, fg="white").pack(side="left", padx=16)
        self._status_lbl = tk.Label(hdr, text="● Stopped", font=("Segoe UI", 10, "bold"),
                                    bg=ACCENT, fg=RED)
        self._status_lbl.pack(side="right", padx=16)

        # Config panel
        cfg_frame = tk.LabelFrame(self, text=" LLM Configuration ", bg=BG, fg=FG_DIM,
                                  font=FONT, bd=1, relief="groove", padx=12, pady=10)
        cfg_frame.pack(fill="x", padx=14, pady=(10, 4))

        # Provider row
        r = tk.Frame(cfg_frame, bg=BG)
        r.pack(fill="x", pady=3)
        tk.Label(r, text="Provider:", width=12, anchor="w", bg=BG, fg=FG, font=FONT).pack(side="left")
        self._provider_var = tk.StringVar(value="gemini")
        for p in PROVIDERS:
            rb = tk.Radiobutton(r, text=p.capitalize(), variable=self._provider_var,
                                value=p, bg=BG, fg=FG, selectcolor=SURFACE,
                                activebackground=BG, activeforeground=FG,
                                font=FONT, command=self._on_provider_change)
            rb.pack(side="left", padx=6)

        # Model row
        r2 = tk.Frame(cfg_frame, bg=BG)
        r2.pack(fill="x", pady=3)
        tk.Label(r2, text="Model:", width=12, anchor="w", bg=BG, fg=FG, font=FONT).pack(side="left")
        self._model_var = tk.StringVar()
        self._model_entry = tk.Entry(r2, textvariable=self._model_var, bg=SURFACE, fg=FG,
                                     insertbackground=FG, relief="flat", font=MONO, width=36)
        self._model_entry.pack(side="left", ipady=4, padx=(0, 8))

        # API key row
        r3 = tk.Frame(cfg_frame, bg=BG)
        r3.pack(fill="x", pady=3)
        self._key_label = tk.Label(r3, text="API Key:", width=12, anchor="w",
                                   bg=BG, fg=FG, font=FONT)
        self._key_label.pack(side="left")
        self._key_var = tk.StringVar()
        self._key_entry = tk.Entry(r3, textvariable=self._key_var, bg=SURFACE, fg=FG,
                                   insertbackground=FG, relief="flat", font=MONO, width=36, show="•")
        self._key_entry.pack(side="left", ipady=4, padx=(0, 8))
        self._key_hint = tk.Label(r3, text="", bg=BG, fg=FG_DIM, font=("Segoe UI", 8))
        self._key_hint.pack(side="left")

        # Save button
        tk.Button(cfg_frame, text="💾  Save Settings", bg=SURFACE, fg=FG,
                  activebackground=ACCENT, activeforeground="white",
                  relief="flat", font=FONT, padx=10, pady=4,
                  command=self._save_settings).pack(anchor="e", pady=(6, 0))

        # Control buttons
        btn_row = tk.Frame(self, bg=BG)
        btn_row.pack(pady=8)

        self._start_btn = tk.Button(
            btn_row, text="▶  Start Orion", width=18,
            bg=GREEN, fg="#1e1e2e", activebackground="#39e060",
            font=("Segoe UI", 11, "bold"), relief="flat", padx=8, pady=8,
            command=self._start_engine
        )
        self._start_btn.pack(side="left", padx=10)

        self._stop_btn = tk.Button(
            btn_row, text="■  Stop Orion", width=18,
            bg=RED, fg="white", activebackground="#cc4444",
            font=("Segoe UI", 11, "bold"), relief="flat", padx=8, pady=8,
            command=self._stop_engine, state="disabled"
        )
        self._stop_btn.pack(side="left", padx=10)

        # ── Interface toggle row (Chat ↔ Voice) ──────────────────────────────
        toggle_row = tk.Frame(self, bg=BG)
        toggle_row.pack(pady=(0, 6))

        tk.Label(toggle_row, text="Interface:", bg=BG, fg=FG_DIM,
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 8))

        self._mode_var = tk.StringVar(value="chat")

        self._chat_btn = tk.Button(
            toggle_row, text="\U0001f4ac  Chat (Primary)", width=16,
            bg=ACCENT, fg="white", activebackground="#6a59e0",
            font=("Segoe UI", 9, "bold"), relief="flat", padx=6, pady=5,
            cursor="hand2",
            command=lambda: self._set_interface("chat")
        )
        self._chat_btn.pack(side="left", padx=4)

        self._voice_btn = tk.Button(
            toggle_row, text="\U0001f3a4  Voice", width=12,
            bg=SURFACE, fg=FG, activebackground="#3a3a55",
            font=("Segoe UI", 9), relief="flat", padx=6, pady=5,
            cursor="hand2",
            command=lambda: self._set_interface("voice")
        )
        self._voice_btn.pack(side="left", padx=4)

        self._both_btn = tk.Button(
            toggle_row, text="Both", width=10,
            bg=SURFACE, fg=FG, activebackground="#3a3a55",
            font=("Segoe UI", 9), relief="flat", padx=6, pady=5,
            cursor="hand2",
            command=lambda: self._set_interface("both")
        )
        self._both_btn.pack(side="left", padx=4)

        # Log console
        log_frame = tk.LabelFrame(self, text=" Live Log ", bg=BG, fg=FG_DIM,
                                  font=FONT, bd=1, relief="groove")
        log_frame.pack(fill="both", expand=True, padx=14, pady=(0, 12))

        self._log = scrolledtext.ScrolledText(
            log_frame, bg="#12121f", fg=FG, font=MONO,
            relief="flat", state="disabled", wrap="word"
        )
        self._log.pack(fill="both", expand=True, padx=4, pady=4)
        self._log.tag_config("err",  foreground=RED)
        self._log.tag_config("warn", foreground=YELLOW)
        self._log.tag_config("ok",   foreground=GREEN)
        self._log.tag_config("dim",  foreground=FG_DIM)

        tk.Button(log_frame, text="Clear", bg=SURFACE, fg=FG_DIM,
                  relief="flat", font=("Segoe UI", 8),
                  command=lambda: self._clear_log()).pack(anchor="e", padx=4, pady=2)

    # ── Settings load/save ─────────────────────────────────────────────
    def _load_settings(self):
        try:
            cfg = read_config()
            provider = cfg.get("llm", {}).get("provider", "gemini")
            model    = cfg.get("llm", {}).get("model", "")
            self._provider_var.set(provider)
            self._model_var.set(model)
        except Exception:
            pass

        env = read_env()
        prov = self._provider_var.get()
        key_env = PROVIDERS.get(prov, {}).get("env_key")
        if key_env:
            self._key_var.set(env.get(key_env, ""))

        self._update_key_label()

    def _save_settings(self):
        provider = self._provider_var.get()
        model    = self._model_var.get().strip()
        api_key  = self._key_var.get().strip()
        base_url = PROVIDERS[provider]["base_url"]

        if not model:
            model = PROVIDERS[provider]["model"]
            self._model_var.set(model)

        # Write config.yaml
        write_config_llm(provider, model, base_url)

        # Write .env
        key_env = PROVIDERS[provider].get("env_key")
        if key_env and api_key:
            env = read_env()
            env[key_env] = api_key
            write_env(env)

        self._append_log(f"✔ Settings saved — provider: {provider}, model: {model}\n", "ok")

    def _on_provider_change(self):
        prov = self._provider_var.get()
        info = PROVIDERS[prov]

        # Update default model
        current = self._model_var.get()
        for p, d in PROVIDERS.items():
            if current == d["model"] and p != prov:
                self._model_var.set(info["model"])
                break

        # Load saved key for this provider
        env = read_env()
        key_env = info.get("env_key")
        if key_env:
            self._key_var.set(env.get(key_env, ""))
            self._key_entry.config(state="normal")
        else:
            self._key_var.set("(not needed for Ollama)")
            self._key_entry.config(state="disabled")

        self._update_key_label()

    def _update_key_label(self):
        prov = self._provider_var.get()
        info = PROVIDERS[prov]
        key_env = info.get("env_key", "")
        hint_url = info.get("key_url", "")
        self._key_label.config(text=f"{key_env or 'API Key'}:" if key_env else "API Key:")
        self._key_hint.config(text=f"→ {hint_url}" if hint_url else "")

    # ── Engine control ─────────────────────────────────────────────────
    def _start_engine(self):
        if self._running:
            return

        self._save_settings()
        self._clear_log()
        self._append_log("Starting Orion engine...\n", "dim")

        env = os.environ.copy()
        # Inject loaded .env vars into subprocess env
        for k, v in read_env().items():
            env[k] = v

        try:
            self._process = subprocess.Popen(
                [sys.executable, str(NOVA_DIR / "main.py")],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                cwd=str(NOVA_DIR),
                env=env,
            )
        except Exception as e:
            self._append_log(f"Failed to start: {e}\n", "err")
            return

        self._running = True
        self._start_btn.config(state="disabled")
        self._stop_btn.config(state="normal")
        self._status_lbl.config(text="● Running", fg=GREEN)

        self._log_thread = threading.Thread(target=self._stream_logs, daemon=True)
        self._log_thread.start()

        # Poll for process exit
        self._poll_process()

    def _set_interface(self, mode: str):
        """Switch Friday between chat (primary) and voice (secondary) modes."""
        # Update button appearance
        btn_map = {
            "chat":  (self._chat_btn,  self._voice_btn, self._both_btn),
            "voice": (self._voice_btn, self._chat_btn,  self._both_btn),
            "both":  (self._both_btn,  self._chat_btn,  self._voice_btn),
        }
        active, *inactive = btn_map.get(mode, (self._chat_btn, self._voice_btn, self._both_btn))
        active.configure(bg=ACCENT, fg="white")
        for btn in inactive:
            btn.configure(bg=SURFACE, fg=FG)

        # Write to config.yaml
        try:
            import yaml
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f)
            cfg.setdefault("channels", {})["default_mode"] = mode
            with open(CONFIG_FILE, "w", encoding="utf-8") as f:
                yaml.dump(cfg, f, default_flow_style=False, allow_unicode=True)
        except Exception as e:
            self._log_line(f"Config save error: {e}", "err")

        # Live-switch if engine is running
        try:
            from core.channel_gateway import get_gateway
            gw = get_gateway()
            if gw:
                if mode == "chat":
                    gw.switch_to_chat()
                elif mode == "voice":
                    gw.switch_to_voice()
                else:
                    gw.switch_to_both()
        except Exception:
            pass  # engine not running yet — config saved for next start

        self._log_line(f"Interface mode: {mode}", "ok")

    def _stop_engine(self):
        if self._process and self._process.poll() is None:
            self._append_log("Stopping Orion...\n", "warn")
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
        self._on_engine_stopped()

    def _stream_logs(self):
        try:
            for line in self._process.stdout:
                self._route_log_line(line)
        except Exception:
            pass

    def _route_log_line(self, line: str):
        tag = "dim"
        low = line.lower()
        if any(w in low for w in ["error", "failed", "exception", "traceback"]):
            tag = "err"
        elif any(w in low for w in ["warn", "warning", "retry"]):
            tag = "warn"
        elif any(w in low for w in ["ready", "online", "started", "success", "✔"]):
            tag = "ok"
        self._append_log(line, tag)

    def _poll_process(self):
        if self._process and self._process.poll() is not None:
            self._on_engine_stopped()
        elif self._running:
            self.after(500, self._poll_process)

    def _on_engine_stopped(self):
        self._running = False
        self._process = None
        self._start_btn.config(state="normal")
        self._stop_btn.config(state="disabled")
        self._status_lbl.config(text="● Stopped", fg=RED)
        self._append_log("── Orion stopped ──\n", "dim")

    # ── Log helpers ────────────────────────────────────────────────────
    def _append_log(self, text: str, tag: str = ""):
        self._log.config(state="normal")
        if tag:
            self._log.insert("end", text, tag)
        else:
            self._log.insert("end", text)
        self._log.see("end")
        self._log.config(state="disabled")

    def _clear_log(self):
        self._log.config(state="normal")
        self._log.delete("1.0", "end")
        self._log.config(state="disabled")

    # ── Close ──────────────────────────────────────────────────────────
    def _on_close(self):
        if self._running:
            if messagebox.askyesno("Orion is running", "Stop Orion and exit?"):
                self._stop_engine()
            else:
                return
        self.destroy()


if __name__ == "__main__":
    app = OrionLauncher()
    app.mainloop()
