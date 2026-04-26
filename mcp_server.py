"""
FRIDAY MCP Server — exposes all Friday actions as MCP tools over SSE.
Any MCP-compatible client (Claude Desktop, Cursor, custom apps) can connect.

Usage:
  python mcp_server.py          # starts on http://127.0.0.1:8001/sse

Then in Claude Desktop config.json:
  {
    "mcpServers": {
      "friday": { "url": "http://127.0.0.1:8001/sse" }
    }
  }
"""

import sys
import os
sys.path.insert(0, os.path.dirname(__file__))

from fastmcp import FastMCP
from dotenv import load_dotenv
load_dotenv()

mcp = FastMCP(
    "Friday",
    instructions="FRIDAY — personal AI assistant. Controls the host PC: apps, files, email, browser, screen, clipboard, media, timers, memory, and live news.",
)


@mcp.tool()
def open_app(name: str) -> str:
    """Open an application on the host PC.
    name: chrome | firefox | vscode | spotify | terminal | notepad |
          calculator | slack | zoom | teams | word | excel | outlook |
          discord | whatsapp | vlc | paint | taskmanager | explorer
    """
    from actions.os_control import OSControlAction
    return OSControlAction().execute("open_app", {"name": name})


@mcp.tool()
def shell_command(command: str) -> str:
    """Run a shell command on the host PC and return its output."""
    from actions.os_control import OSControlAction
    return OSControlAction().execute("shell_command", {"command": command})


@mcp.tool()
def volume(direction: str = "", level: int = -1) -> str:
    """Control system volume.
    direction: up | down | mute | unmute   OR   level: 0-100
    """
    params = {}
    if level >= 0:
        params["level"] = level
    else:
        params["direction"] = direction
    from actions.os_control import OSControlAction
    return OSControlAction().execute("volume", params)


@mcp.tool()
def media_control(command: str) -> str:
    """Control media playback. command: play | pause | next | previous | stop"""
    from actions.os_control import OSControlAction
    return OSControlAction().execute("media_control", {"command": command})


@mcp.tool()
def file_read(path: str) -> str:
    """Read the contents of a file on the host PC."""
    from actions.file_system import FileSystemAction
    return FileSystemAction().execute("file_read", {"path": path})


@mcp.tool()
def file_write(path: str, content: str) -> str:
    """Write content to a file on the host PC."""
    from actions.file_system import FileSystemAction
    return FileSystemAction().execute("file_write", {"path": path, "content": content})


@mcp.tool()
def file_search(directory: str, query: str) -> str:
    """Search for files matching a query in a directory."""
    from actions.file_system import FileSystemAction
    return FileSystemAction().execute("file_search", {"directory": directory, "query": query})


@mcp.tool()
def web_search(query: str) -> str:
    """Search the web via DuckDuckGo and return a spoken-style answer."""
    from actions.web_search import WebSearchAction
    return WebSearchAction().execute("web_search", {"query": query})


@mcp.tool()
def get_news() -> str:
    """Fetch live global headlines from BBC, CNBC, NYT, and Al Jazeera."""
    from actions.news import NewsAction
    return NewsAction().execute("get_news", {})


@mcp.tool()
def browser_open(url: str) -> str:
    """Open a URL in the host's default browser."""
    from actions.browser import BrowserAction
    return BrowserAction().execute("browser_open", {"url": url})


@mcp.tool()
def browser_search(query: str) -> str:
    """Open a Google search in the host's browser."""
    from actions.browser import BrowserAction
    return BrowserAction().execute("browser_search", {"query": query})


@mcp.tool()
def email_send(to: str, subject: str, body: str) -> str:
    """Send an email from the configured account."""
    from actions.email_action import EmailAction
    return EmailAction().execute("email_send", {"to": to, "subject": subject, "body": body})


@mcp.tool()
def email_read(count: int = 5) -> str:
    """Read the latest N emails from the inbox."""
    from actions.email_action import EmailAction
    return EmailAction().execute("email_read", {"count": count})


@mcp.tool()
def screenshot(path: str = "") -> str:
    """Take a screenshot of the current screen."""
    from actions.screen import ScreenAction
    return ScreenAction().execute("screenshot", {"path": path})


@mcp.tool()
def screen_read() -> str:
    """Read the title and content of the currently active window."""
    from actions.screen import ScreenAction
    return ScreenAction().execute("screen_read", {"mode": "window"})


@mcp.tool()
def screen_ocr() -> str:
    """OCR the screen — extract all visible text from the display."""
    from actions.screen import ScreenAction
    return ScreenAction().execute("screen_ocr", {})


@mcp.tool()
def clipboard_read() -> str:
    """Read the current clipboard contents."""
    from actions.clipboard import ClipboardAction
    return ClipboardAction().execute("clipboard_read", {})


@mcp.tool()
def clipboard_write(text: str) -> str:
    """Write text to the clipboard."""
    from actions.clipboard import ClipboardAction
    return ClipboardAction().execute("clipboard_write", {"text": text})


@mcp.tool()
def memory_set(key: str, value: str) -> str:
    """Store a fact in Friday's persistent memory."""
    from actions.memory import MemoryAction
    return MemoryAction().execute("memory_set", {"key": key, "value": value})


@mcp.tool()
def memory_get(key: str) -> str:
    """Retrieve a stored fact from Friday's memory."""
    from actions.memory import MemoryAction
    return MemoryAction().execute("memory_get", {"key": key})


@mcp.tool()
def set_timer(duration_seconds: int, label: str = "Timer") -> str:
    """Set a countdown timer that fires an alert when done."""
    from actions.alerts import AlertAction
    return AlertAction().execute("set_timer", {"duration_seconds": duration_seconds, "label": label})


@mcp.tool()
def set_reminder(message: str, delay_minutes: int) -> str:
    """Set a reminder that fires after delay_minutes."""
    from actions.alerts import AlertAction
    return AlertAction().execute("set_reminder", {"message": message, "delay_minutes": delay_minutes})


@mcp.resource("friday://status")
def friday_status() -> str:
    """Returns Friday's current runtime status."""
    import datetime, platform
    return (
        f"FRIDAY v7.0 · Online\n"
        f"Time: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"OS: {platform.system()} {platform.version()}\n"
        f"Tools: 21 MCP tools registered\n"
        f"Status: All systems nominal, boss."
    )


@mcp.prompt()
def morning_briefing() -> str:
    """Ask Friday for a full morning briefing."""
    return (
        "Give me a morning briefing: current time, top world news headlines, "
        "any reminders I have set, and one witty line to start the day."
    )


@mcp.prompt()
def summarize_screen() -> str:
    """Ask Friday to read and summarise what's on screen."""
    return "Read what's currently on my screen and give me a concise summary of what I'm looking at."


def main():
    import uvicorn
    print("\n  FRIDAY MCP Server starting on http://127.0.0.1:8001/sse")
    print("  Connect via Claude Desktop, Cursor, or any MCP client.\n")
    mcp.run(transport="sse", host="127.0.0.1", port=8001)


if __name__ == "__main__":
    main()
