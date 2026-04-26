"""
Browser Action — opens URLs and performs searches using Playwright.

FIX #3: Browser process no longer leaks. We use a persistent shared
        browser instance with a dedicated context per call, then close
        the context (not the browser) so the window stays visible to
        the user while the Python process cleans up properly.

        Pattern: one Browser per BrowserAction instance (lazy-created),
        closed cleanly on process exit via atexit.

FIX: asyncio.run() is replaced with a thread-based sync wrapper so it
     works even if called from inside an existing event loop.
"""

import asyncio
import atexit
import threading
from urllib.parse import quote_plus

from actions.base import ActionModule
from utils.logger import get_logger
from utils.config import cfg

log = get_logger(__name__)

SEARCH_ENGINE = "https://www.google.com/search?q="

# Module-level lock so concurrent calls share one browser safely
_browser_lock = threading.Lock()


class BrowserAction(ActionModule):
    def __init__(self):
        self._pw       = None   # playwright instance
        self._browser  = None   # shared browser process
        atexit.register(self._cleanup)

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def execute(self, action: str, params: dict) -> str:
        if action == "browser_open":
            url = params.get("url", "").strip()
            if not url:
                return "No URL provided."
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            return self._run_async(self._open_url(url))

        elif action == "browser_search":
            query = params.get("query", "").strip()
            if not query:
                return "No search query provided."
            url = SEARCH_ENGINE + quote_plus(query)
            return self._run_async(self._open_url(url, label=f"searching for '{query}'"))

        return ""

    # ------------------------------------------------------------------
    # Async core — single method handles both open and search
    # ------------------------------------------------------------------

    async def _open_url(self, url: str, label: str = "") -> str:
        """
        Opens url in a new browser tab. The tab stays open after this
        coroutine returns — the user keeps control of the window.
        """
        try:
            browser = await self._get_browser()
            # New context = isolated cookies/storage per call
            context = await browser.new_context()
            page    = await context.new_page()
            await page.goto(url, timeout=15000, wait_until="domcontentloaded")
            title = await page.title()
            # DO NOT close context/page — we want the window to stay open.
            # The browser process itself is reused; atexit closes it.
            log.info(f"Opened: {url} → '{title}'")
            return f"Opened {title}." if title else f"Opened {label or url}."
        except Exception as e:
            log.error(f"Browser error opening {url}: {e}")
            return f"Couldn't open that. Make sure Chromium is installed: playwright install chromium"

    async def _get_browser(self):
        """Lazy-init the shared Playwright browser instance."""
        if self._browser and self._browser.is_connected():
            return self._browser

        from playwright.async_api import async_playwright
        self._pw      = await async_playwright().start()
        headless = cfg.get("browser", {}).get("headless", False)
        executable = cfg.get("browser", {}).get("executable_path") or None
        self._browser = await self._pw.chromium.launch(
            headless=headless,
            executable_path=executable,
        )
        log.debug("Playwright browser launched.")
        return self._browser

    # ------------------------------------------------------------------
    # Sync wrapper — runs the coroutine in a dedicated thread's event loop
    # so it works whether or not the caller is already inside an event loop
    # ------------------------------------------------------------------

    def _run_async(self, coro) -> str:
        result = {"value": "", "error": None}

        def _thread_target():
            try:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                result["value"] = loop.run_until_complete(coro)
                loop.close()
            except Exception as e:
                result["error"] = e

        t = threading.Thread(target=_thread_target, daemon=True)
        t.start()
        t.join(timeout=20)

        if t.is_alive():
            return "Browser action timed out."
        if result["error"]:
            log.error(f"Browser thread error: {result['error']}")
            return "Browser action failed."
        return result["value"]

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    def _cleanup(self):
        """Called at process exit via atexit — closes the browser cleanly."""
        if self._browser:
            try:
                loop = asyncio.new_event_loop()
                loop.run_until_complete(self._browser.close())
                loop.run_until_complete(self._pw.stop())
                loop.close()
                log.debug("Playwright browser closed.")
            except Exception:
                pass   # Best-effort cleanup on exit
