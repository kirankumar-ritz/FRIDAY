"""
Friday v8 — Text Chat Interface (v8.1: ConversationalEngine wired)
===================================================================
Text chat window — now routes through ConversationalEngine
exactly like voice does. Same formatting, same engagement layer,
same context tracking. Text and voice are now fully equivalent.

Architecture:
  Text input → ConversationalEngine.process_turn(source="text")
                  ├── EngagementLayer
                  ├── ContextTracker
                  ├── ResponseFormatter
                  └── ProactivityEngine
             → OutputRouter → Chat reply (displayed here)
                            → TTS speak (if both mode)

Fallback: if ConversationalEngine not available → InputRouter directly.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import scrolledtext
import threading
from pathlib import Path
from utils.logger import get_logger

log = get_logger(__name__)

BG       = "#0f0f13"
SURFACE  = "#1a1a24"
SURFACE2 = "#22222f"
ACCENT   = "#7c6af7"
GREEN    = "#50fa7b"
YELLOW   = "#f1fa8c"
FG       = "#e2e2e8"
FG_DIM   = "#6c7086"
FONT     = ("Segoe UI", 11)
MONO     = ("Consolas", 10)


class ChatInterface(tk.Toplevel):
    """
    Floating text chat window.
    Routes through ConversationalEngine — same brain as voice.
    """

    def __init__(self, master, input_router, output_router,
                 conv_engine=None):
        super().__init__(master)
        self._input_router  = input_router
        self._output_router = output_router
        self._conv_engine   = conv_engine   # ConversationalEngine (preferred path)

        self.title("Friday — Text Chat")
        self.geometry("520x600")
        self.configure(bg=BG)
        self.resizable(True, True)

        self._build_ui()
        self._bind_keys()
        self.protocol("WM_DELETE_WINDOW", self.hide)
        log.info("Chat interface ready (ConversationalEngine wired)" if conv_engine
                 else "Chat interface ready (fallback mode)")

    def set_conversational_engine(self, engine):
        """Wire in ConversationalEngine after build (avoids circular init)."""
        self._conv_engine = engine
        log.info("ChatInterface: ConversationalEngine wired in")

    # ── UI construction ──────────────────────────────────────────────────────

    def _build_ui(self):
        header = tk.Frame(self, bg=SURFACE, height=40)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(
            header, text="⬡ FRIDAY  —  Text Mode",
            bg=SURFACE, fg=ACCENT, font=("Segoe UI", 10, "bold"),
            padx=12
        ).pack(side="left", pady=8)
        tk.Label(
            header, text="Ctrl+Shift+F = voice",
            bg=SURFACE, fg=FG_DIM, font=("Segoe UI", 9),
            padx=8
        ).pack(side="right", pady=8)

        self._log = scrolledtext.ScrolledText(
            self, bg=BG, fg=FG, font=MONO,
            relief="flat", bd=0, padx=10, pady=8,
            wrap="word", state="disabled",
            insertbackground=ACCENT,
        )
        self._log.pack(fill="both", expand=True, padx=0, pady=0)
        self._log.tag_config("user",    foreground=ACCENT)
        self._log.tag_config("friday",  foreground=GREEN)
        self._log.tag_config("system",  foreground=YELLOW)
        self._log.tag_config("dim",     foreground=FG_DIM)

        bar = tk.Frame(self, bg=SURFACE2, pady=8)
        bar.pack(fill="x", side="bottom")

        self._entry = tk.Entry(
            bar, bg=SURFACE, fg=FG, font=FONT,
            relief="flat", bd=0, insertbackground=ACCENT,
        )
        self._entry.pack(side="left", fill="x", expand=True, padx=(10, 6), ipady=6)

        send_btn = tk.Button(
            bar, text="Send", bg=ACCENT, fg="#fff",
            font=("Segoe UI", 9, "bold"),
            relief="flat", bd=0, padx=14, pady=6,
            activebackground="#6a59e0", activeforeground="#fff",
            cursor="hand2",
            command=self._on_send,
        )
        send_btn.pack(side="right", padx=(0, 10))

        self._append_system("Friday text chat ready. Type anything — same brain as voice.")

    def _bind_keys(self):
        self._entry.bind("<Return>",       lambda e: self._on_send())
        self._entry.bind("<Shift-Return>", lambda e: self._entry.insert("end", "\n"))
        self.bind_all("<Control-Shift-F>", lambda e: self._toggle_mode())
        self._entry.focus_set()

    # ── Send / receive ───────────────────────────────────────────────────────

    def _on_send(self):
        text = self._entry.get().strip()
        if not text:
            return
        self._entry.delete(0, "end")
        self._append("You", text, "user")

        threading.Thread(
            target=self._process,
            args=(text,),
            daemon=True,
            name="ChatProcess",
        ).start()

    def _process(self, text: str):
        """
        Route message through ConversationalEngine (preferred)
        or fall back to InputRouter directly.

        ConversationalEngine gives us:
          - EngagementLayer (tone, forbidden phrase stripping)
          - ResponseFormatter (sentence limits, no markdown)
          - ContextTracker (proper goal + topic continuity)
          - ProactivityEngine (next-step suggestions)

        Without it, text chat gets raw unformatted agent output.
        """
        try:
            self._append_system("thinking…")
            result = self._route(text)
            self._clear_last_system()
            self._append("Friday", result, "friday")
        except Exception as e:
            self._clear_last_system()
            log.error(f"[ChatInterface] Process error: {e}", exc_info=True)
            self._append_system(f"Error: {e}")

    def _route(self, text: str) -> str:
        """Route through ConversationalEngine or fall back to InputRouter."""
        # Primary path: ConversationalEngine (same as voice)
        if self._conv_engine is not None:
            try:
                result = self._conv_engine.process_turn(
                    transcript=text,
                    source="text",
                )
                return result.text or "Done."
            except Exception as e:
                log.error(f"[ChatInterface] ConversationalEngine error: {e} — falling back")

        # Fallback: InputRouter directly (original behaviour)
        try:
            return self._input_router.route_text(text, source="text") or "Done."
        except Exception as e:
            log.error(f"[ChatInterface] InputRouter error: {e}")
            return "Something went wrong."

    # ── Display helpers ──────────────────────────────────────────────────────

    def _append(self, speaker: str, text: str, tag: str):
        self._log.configure(state="normal")
        self._log.insert("end", f"\n{speaker}  ", tag)
        self._log.insert("end", text + "\n", "")
        self._log.see("end")
        self._log.configure(state="disabled")

    def _append_system(self, text: str):
        self._log.configure(state="normal")
        self._log.insert("end", f"\n» {text}\n", "dim")
        self._log.see("end")
        self._log.configure(state="disabled")

    def _clear_last_system(self):
        self._log.configure(state="normal")
        idx = self._log.search("» thinking…", "1.0", stopindex="end")
        if idx:
            line_start = f"{idx} linestart"
            line_end   = f"{idx} lineend+1c"
            self._log.delete(line_start, line_end)
        self._log.configure(state="disabled")

    # ── Visibility ───────────────────────────────────────────────────────────

    def show(self):
        self.deiconify()
        self._entry.focus_set()

    def hide(self):
        self.withdraw()

    def _toggle_mode(self):
        try:
            self.master.event_generate("<<VoiceMode>>")
        except Exception:
            pass

    def post_friday_reply(self, text: str):
        """Called by OutputRouter to display Friday's reply in chat."""
        self._append("Friday", text, "friday")
