"""
Web Search Action — gets live answers via DuckDuckGo Instant Answer API.
No API key needed. Falls back to browser search if no instant answer.
"""

import urllib.request
import urllib.parse
import json
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)


class WebSearchAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        query = params.get("query", "").strip()
        if not query:
            return "What would you like me to search for?"

        if action == "web_search":
            return self._instant_answer(query)
        return ""

    def _instant_answer(self, query: str) -> str:
        """
        DuckDuckGo Instant Answer API — free, no key needed.
        Returns spoken summary or falls back to browser.
        """
        try:
            encoded = urllib.parse.quote_plus(query)
            url     = f"https://api.duckduckgo.com/?q={encoded}&format=json&no_html=1&skip_disambig=1"
            req     = urllib.request.Request(url, headers={"User-Agent": "Nova/4.2"})

            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode())

            # Try instant answer sources in priority order
            answer = (
                data.get("Answer")
                or data.get("AbstractText")
                or (data.get("RelatedTopics") or [{}])[0].get("Text", "")
            )

            if answer and len(answer) > 10:
                # Truncate to speakable length
                answer = answer[:300].rsplit(".", 1)[0] + "."
                log.info(f"Web search result for '{query}': {answer[:80]}...")
                return answer

            # No instant answer — open browser
            log.info(f"No instant answer for '{query}' — opening browser")
            self._open_browser(query)
            return f"I couldn't find a quick answer. Opening search results for {query}."

        except Exception as e:
            log.warning(f"Web search failed: {e}")
            self._open_browser(query)
            return f"Searching for {query} in your browser."

    def _open_browser(self, query: str):
        try:
            import subprocess
            encoded = urllib.parse.quote_plus(query)
            url     = f"https://www.google.com/search?q={encoded}"
            subprocess.Popen(f'start "" "{url}"', shell=True)
        except Exception as e:
            log.error(f"Browser fallback failed: {e}")
