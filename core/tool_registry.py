from __future__ import annotations

from typing import Callable, Dict, List, Optional
"""
Tool Registry — MCP-inspired dynamic tool management.

Tools are registered with metadata (name, description, triggers, cost).
Router uses registry to select the right tool without loading all of them.

Cost levels:
  0 = instant (no I/O, pure Python)
  1 = fast (<100ms, local I/O)
  2 = network (100ms-2s, API calls)
  3 = slow (2s+, heavy operations)
"""

from dataclasses import dataclass, field
from typing import Callable
from utils.logger import get_logger

log = get_logger(__name__)


@dataclass
class ToolSpec:
    name: str
    description: str
    actions: List[str]          # action strings this tool handles
    cost: int = 1               # 0=instant, 1=fast, 2=network, 3=slow
    requires_network: bool = False
    requires_windows: bool = False
    lazy_load: bool = True      # don't instantiate until first use
    _instance: object = field(default=None, repr=False)
    _factory: Callable = field(default=None, repr=False)

    def get_instance(self):
        if self._instance is None and self._factory:
            self._instance = self._factory()
            log.debug(f"Lazy-loaded tool: {self.name}")
        return self._instance


class ToolRegistry:
    """
    Central registry of all available tools.
    Provides lazy loading, capability queries, conflict detection.
    """

    def __init__(self):
        self._tools: Dict[str, ToolSpec] = {}
        self._action_map: Dict[str, str] = {}  # action → tool_name
        self._register_defaults()

    def _register_defaults(self):
        """Register all built-in tools."""
        from actions.os_control import OSControlAction
        from actions.file_system import FileSystemAction
        from actions.browser import BrowserAction
        from actions.email_action import EmailAction
        from actions.conversation import ConversationAction
        from actions.web_search import WebSearchAction
        from actions.memory import MemoryAction
        from actions.screen import ScreenAction
        from actions.alerts import AlertAction
        from actions.clipboard import ClipboardAction
        from actions.news import NewsAction
        from actions.vision import VisionAction
        from actions.spotify_action import SpotifyAction
        from actions.youtube_action import YouTubeAction
        from actions.system_health import SystemHealthAction
        from actions.weather_action import WeatherAction
        from actions.proactive import ProactiveAction

        specs = [
            ToolSpec(
                name="os_control",
                description="Open apps, run shell commands, control volume/brightness/media",
                actions=["open_app","shell_command","volume","brightness","media_control","window_control"],
                cost=1, requires_windows=True,
                _factory=OSControlAction,
            ),
            ToolSpec(
                name="file_system",
                description="Read, write, and search files on disk",
                actions=["file_read","file_write","file_search"],
                cost=1,
                _factory=FileSystemAction,
            ),
            ToolSpec(
                name="browser",
                description="Open URLs and search the web in a browser window",
                actions=["browser_open","browser_search"],
                cost=2, requires_network=True,
                _factory=BrowserAction,
            ),
            ToolSpec(
                name="email",
                description="Send and read emails via SMTP/IMAP",
                actions=["email_send","email_read"],
                cost=2, requires_network=True,
                _factory=EmailAction,
            ),
            ToolSpec(
                name="web_search",
                description="Live web search via DuckDuckGo — returns spoken answer",
                actions=["web_search"],
                cost=2, requires_network=True,
                _factory=WebSearchAction,
            ),
            ToolSpec(
                name="memory",
                description="Persistent user memory — names, preferences, facts",
                actions=["memory_set","memory_get","memory_forget"],
                cost=0,
                _factory=MemoryAction,
            ),
            ToolSpec(
                name="screen",
                description="Read active window, take screenshots, OCR screen text",
                actions=["screen_read","screenshot","screen_ocr"],
                cost=1, requires_windows=True,
                _factory=ScreenAction,
            ),
            ToolSpec(
                name="alerts",
                description="Timers and reminders that fire proactively",
                actions=["set_timer","set_reminder","cancel_timer"],
                cost=0,
                _factory=AlertAction,
            ),
            ToolSpec(
                name="clipboard",
                description="Read and write Windows clipboard",
                actions=["clipboard_read","clipboard_write","clipboard_clear"],
                cost=0, requires_windows=True,
                _factory=ClipboardAction,
            ),
            ToolSpec(
                name="conversation",
                description="Pure conversational responses — no system action",
                actions=["conversation"],
                cost=0,
                _factory=ConversationAction,
            ),
            ToolSpec(
                name="news",
                description="Live global news briefing from BBC, CNBC, NYT, Al Jazeera",
                actions=["get_news"],
                cost=2, requires_network=True,
                _factory=NewsAction,
            ),
            ToolSpec(
                name="vision",
                description="Screen vision — describe what is on screen using Gemini Flash",
                actions=["vision_describe"],
                cost=2, requires_network=True,
                _factory=VisionAction,
            ),
            ToolSpec(
                name="spotify",
                description="Spotify music control — play, pause, skip, volume, search",
                actions=["spotify_play","spotify_pause","spotify_resume",
                         "spotify_next","spotify_previous","spotify_volume","spotify_current"],
                cost=2, requires_network=True,
                _factory=SpotifyAction,
            ),
            ToolSpec(
                name="youtube",
                description="YouTube audio playback via yt-dlp",
                actions=["youtube_play","youtube_stop"],
                cost=2, requires_network=True,
                _factory=YouTubeAction,
            ),
            ToolSpec(
                name="system_health",
                description="System stats — CPU, RAM, disk, battery, processes",
                actions=["system_status","system_cpu","system_ram","system_disk",
                         "system_battery","system_processes","system_kill"],
                cost=0,
                _factory=SystemHealthAction,
            ),
            ToolSpec(
                name="weather",
                description="Rich weather via OpenWeatherMap — current and forecast",
                actions=["weather_current","weather_forecast"],
                cost=2, requires_network=True,
                _factory=WeatherAction,
            ),
            ToolSpec(
                name="proactive",
                description="Manual morning briefing and proactive scheduler status",
                actions=["morning_briefing","proactive_status"],
                cost=1,
                _factory=ProactiveAction,
            ),
        ]

        for spec in specs:
            self.register(spec)

    def register(self, spec: ToolSpec):
        """Register a tool and map its actions."""
        self._tools[spec.name] = spec
        for action in spec.actions:
            if action in self._action_map:
                log.warning(f"Action '{action}' already registered to '{self._action_map[action]}' — overwriting with '{spec.name}'")
            self._action_map[action] = spec.name
        log.debug(f"Registered tool: {spec.name} ({len(spec.actions)} actions)")

    def get_for_action(self, action: str) -> Optional[object]:
        """Return the tool instance for a given action."""
        tool_name = self._action_map.get(action)
        if not tool_name:
            return None
        return self._tools[tool_name].get_instance()

    def get_spec(self, action: str) -> Optional[ToolSpec]:
        tool_name = self._action_map.get(action)
        return self._tools.get(tool_name)

    def action_cost(self, action: str) -> int:
        spec = self.get_spec(action)
        return spec.cost if spec else 2

    def list_actions(self) -> List[str]:
        return list(self._action_map.keys())

    def summary(self) -> str:
        lines = [f"Tool Registry — {len(self._tools)} tools, {len(self._action_map)} actions"]
        for name, spec in self._tools.items():
            lines.append(f"  {name} (cost={spec.cost}): {', '.join(spec.actions)}")
        return "\n".join(lines)
