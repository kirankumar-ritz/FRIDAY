"""
Friday - cinematic command bridge UI.
Full-screen, always-on-top, JARVIS-inspired operations surface for the
always-on conversational runtime.
"""

from __future__ import annotations

import math
import queue
import random
import tkinter as tk
from tkinter import font as tkfont

ui_queue: queue.Queue = queue.Queue()


def post(event: str, data: str = ""):
    try:
        ui_queue.put_nowait((event, data))
    except Exception:
        pass


C = {
    "bg": "#031018",
    "panel": "#071f2d",
    "panel_alt": "#0b2938",
    "line": "#14495f",
    "glow": "#31d7ff",
    "glow_soft": "#178ca7",
    "accent": "#ff8a2a",
    "warn": "#ffc04d",
    "good": "#6df7d1",
    "text": "#d9fbff",
    "muted": "#73adc0",
    "ink": "#05131b",
}

STATE_STYLE = {
    "idle": ("SYSTEM READY", C["good"]),
    "wake": ("ATTENTION", C["accent"]),
    "listening": ("LISTENING", C["warn"]),
    "thinking": ("REASONING", C["accent"]),
    "speaking": ("RESPONDING", C["glow"]),
}


class FridayHUD(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("FRIDAY Command Bridge")
        self.configure(bg=C["bg"])
        self.attributes("-topmost", True)
        self.state("zoomed")
        self.minsize(1280, 760)

        self._state = "idle"
        self._transcript = "Awaiting conversational input."
        self._response = "Systems nominal."
        self._tick = 0.0
        self._sweep = 0.0
        self._history: list[tuple[str, str]] = []
        self._metrics = {
            "mode": "ALWAYS ON",
            "runtime": "VOICE + TEXT",
            "memory": "PERSISTENT",
            "latency": "LOW",
        }
        self._fullscreen = True

        self.bind("<Escape>", self._toggle_fullscreen)
        self.bind("<F11>", self._toggle_fullscreen)
        self.bind("q", lambda _e: self.destroy())

        self.canvas = tk.Canvas(self, bg=C["bg"], highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)

        self._title_font = tkfont.Font(family="Bahnschrift SemiCondensed", size=24, weight="bold")
        self._label_font = tkfont.Font(family="Consolas", size=11)
        self._mono_font = tkfont.Font(family="Consolas", size=14)
        self._small_mono = tkfont.Font(family="Consolas", size=10)
        self._hero_font = tkfont.Font(family="Bahnschrift", size=62, weight="bold")

        self.after(30, self._animate)
        self.after(60, self._poll_queue)

    def _toggle_fullscreen(self, _event=None):
        self._fullscreen = not self._fullscreen
        self.attributes("-fullscreen", self._fullscreen)
        if not self._fullscreen:
            self.state("normal")
            self.geometry("1440x900")

    def _poll_queue(self):
        updated = False
        try:
            while True:
                event, data = ui_queue.get_nowait()
                updated = True
                if event == "state":
                    self._state = data or "idle"
                elif event == "transcript":
                    self._transcript = data or ""
                    self._history.append(("USER", data))
                elif event == "response":
                    self._response = data or ""
                    self._history.append(("FRIDAY", data))
                self._history = self._history[-8:]
        except queue.Empty:
            pass

        if updated:
            self.canvas.delete("all")
            self._draw()
        self.after(60, self._poll_queue)

    def _animate(self):
        self._tick += 0.05
        self._sweep = (self._sweep + 2.2) % 360
        self.canvas.delete("all")
        self._draw()
        self.after(33, self._animate)

    def _draw(self):
        w = self.canvas.winfo_width() or self.winfo_screenwidth()
        h = self.canvas.winfo_height() or self.winfo_screenheight()
        self.canvas.create_rectangle(0, 0, w, h, fill=C["bg"], outline="")

        self._draw_grid(w, h)
        self._draw_header(w)
        self._draw_radar(w, h)
        self._draw_wave_core(w, h)
        self._draw_side_panels(w, h)
        self._draw_footer(w, h)

    def _draw_grid(self, w: int, h: int):
        step = 56
        for x in range(0, w, step):
            self.canvas.create_line(x, 0, x, h, fill="#0a2230", width=1)
        for y in range(0, h, step):
            self.canvas.create_line(0, y, w, y, fill="#0a2230", width=1)

        for i in range(8):
            y = 80 + i * 90
            self.canvas.create_line(0, y, w, y, fill="#08202c", width=2)

    def _draw_header(self, w: int):
        state_label, state_color = STATE_STYLE.get(self._state, STATE_STYLE["idle"])
        self.canvas.create_text(48, 42, anchor="w", text="FRIDAY / AUTONOMOUS COMMAND BRIDGE",
                                fill=C["glow"], font=self._title_font)
        self.canvas.create_text(52, 82, anchor="w", text=state_label,
                                fill=state_color, font=("Bahnschrift", 18, "bold"))
        self.canvas.create_text(w - 52, 42, anchor="e", text="ALWAYS-ON CONVERSATIONAL CORE",
                                fill=C["muted"], font=self._mono_font)
        self.canvas.create_text(w - 52, 82, anchor="e", text="SERVER READY / STREAM CAPABLE",
                                fill=C["warn"], font=self._label_font)

        self.canvas.create_line(42, 105, w - 42, 105, fill=C["line"], width=2)

    def _draw_radar(self, w: int, h: int):
        cx, cy = w * 0.5, h * 0.49
        outer = min(w, h) * 0.22
        mid = outer * 0.74
        inner = outer * 0.46

        for radius, color in ((outer, C["line"]), (mid, "#1b6b82"), (inner, "#1d8aa0")):
            self.canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                                    outline=color, width=2)

        for deg in range(0, 360, 30):
            angle = math.radians(deg)
            x = cx + outer * math.cos(angle)
            y = cy + outer * math.sin(angle)
            self.canvas.create_line(cx, cy, x, y, fill="#113847", width=1)

        pulse = 12 + abs(math.sin(self._tick * 2.0)) * 24
        self.canvas.create_oval(cx - pulse, cy - pulse, cx + pulse, cy + pulse,
                                outline=C["accent"], width=3)

        sweep_angle = math.radians(self._sweep - 90)
        sx = cx + outer * math.cos(sweep_angle)
        sy = cy + outer * math.sin(sweep_angle)
        self.canvas.create_line(cx, cy, sx, sy, fill=C["glow"], width=3)

        for i in range(9):
            angle = math.radians((self._sweep * 0.8 + i * 41) % 360)
            radius = inner + ((i * 23) % int(outer - inner + 1))
            px = cx + radius * math.cos(angle)
            py = cy + radius * math.sin(angle)
            size = 3 + (i % 3)
            self.canvas.create_oval(px - size, py - size, px + size, py + size,
                                    fill=C["good"] if i % 2 else C["glow"], outline="")

        self.canvas.create_text(cx, cy - 18, text="FRIDAY", fill=C["text"], font=self._hero_font)
        self.canvas.create_text(cx, cy + 44, text="AUTONOMOUS VOICE GRID", fill=C["muted"],
                                font=("Consolas", 16, "bold"))

    def _draw_wave_core(self, w: int, h: int):
        cx, cy = w * 0.5, h * 0.49
        base_y = cy + 230
        width = 360
        color = STATE_STYLE.get(self._state, STATE_STYLE["idle"])[1]

        points = []
        for i in range(64):
            x = cx - width / 2 + i * (width / 63)
            amp = 12 + 28 * max(0.15, abs(math.sin(self._tick * 1.6 + i * 0.22)))
            if self._state == "thinking":
                amp *= 0.75
            elif self._state == "speaking":
                amp *= 1.35
            elif self._state == "listening":
                amp *= 1.15
            y = base_y + math.sin(self._tick * 3.1 + i * 0.4) * amp
            points.extend([x, y])

        self.canvas.create_line(*points, fill=color, width=3, smooth=True)
        self.canvas.create_line(cx - width / 2, base_y, cx + width / 2, base_y, fill=C["line"], width=1)

    def _draw_side_panels(self, w: int, h: int):
        left = 42
        top = 140
        panel_w = 360
        panel_h = h - 250
        right_x = w - panel_w - 42

        self._draw_panel(left, top, panel_w, panel_h, "LIVE TRANSCRIPT", self._transcript, "USER INPUT")
        self._draw_panel(right_x, top, panel_w, panel_h, "RESPONSE STREAM", self._response, "SYSTEM OUTPUT")

        self._draw_metrics_panel(left, h - 150, panel_w, 92)
        self._draw_history_panel(right_x, h - 230, panel_w, 172)

    def _draw_panel(self, x: int, y: int, w: int, h: int, title: str, body: str, sub: str):
        self.canvas.create_rectangle(x, y, x + w, y + h, fill=C["panel"], outline=C["line"], width=2)
        self.canvas.create_rectangle(x + 14, y + 14, x + w - 14, y + 48, fill=C["ink"], outline=C["line"], width=1)
        self.canvas.create_text(x + 26, y + 31, anchor="w", text=title, fill=C["glow"], font=("Bahnschrift", 16, "bold"))
        self.canvas.create_text(x + w - 20, y + 31, anchor="e", text=sub, fill=C["muted"], font=self._small_mono)
        self.canvas.create_text(x + 22, y + 72, anchor="nw", width=w - 44,
                                text=(body or "...").upper(), fill=C["text"], font=self._mono_font)

        for i in range(6):
            yy = y + 120 + i * 58
            self.canvas.create_line(x + 18, yy, x + w - 18, yy, fill="#0d3242", width=1)

    def _draw_metrics_panel(self, x: int, y: int, w: int, h: int):
        self.canvas.create_rectangle(x, y, x + w, y + h, fill=C["panel_alt"], outline=C["line"], width=2)
        self.canvas.create_text(x + 18, y + 18, anchor="w", text="OPERATIONAL TELEMETRY",
                                fill=C["glow"], font=("Bahnschrift", 15, "bold"))
        col_w = (w - 36) / 4
        for idx, (label, value) in enumerate(self._metrics.items()):
            px = x + 18 + idx * col_w
            self.canvas.create_text(px, y + 42, anchor="w", text=label.upper(),
                                    fill=C["muted"], font=self._small_mono)
            self.canvas.create_text(px, y + 68, anchor="w", text=value,
                                    fill=C["warn"] if idx == 3 else C["text"], font=("Consolas", 13, "bold"))

    def _draw_history_panel(self, x: int, y: int, w: int, h: int):
        self.canvas.create_rectangle(x, y, x + w, y + h, fill=C["panel_alt"], outline=C["line"], width=2)
        self.canvas.create_text(x + 18, y + 18, anchor="w", text="TURN HISTORY",
                                fill=C["glow"], font=("Bahnschrift", 15, "bold"))
        rows = self._history[-5:] or [("SYSTEM", "Conversation history will appear here.")]
        for idx, (speaker, text) in enumerate(rows):
            yy = y + 44 + idx * 24
            color = C["accent"] if speaker == "USER" else C["good"]
            self.canvas.create_text(x + 18, yy, anchor="nw", text=speaker, fill=color, font=self._small_mono)
            self.canvas.create_text(x + 94, yy, anchor="nw", width=w - 112,
                                    text=text, fill=C["text"], font=self._small_mono)

    def _draw_footer(self, w: int, h: int):
        self.canvas.create_line(42, h - 40, w - 42, h - 40, fill=C["line"], width=2)
        footer = "ESC / F11 TO TOGGLE FULLSCREEN   |   Q TO QUIT   |   ALWAYS-ON VOICE CAPTURE ACTIVE"
        self.canvas.create_text(48, h - 18, anchor="w", text=footer, fill=C["muted"], font=self._small_mono)
        self.canvas.create_text(w - 48, h - 18, anchor="e", text="IRONWORK CONSOLE / MARK VII STYLE",
                                fill=C["glow_soft"], font=self._small_mono)
