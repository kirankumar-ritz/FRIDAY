"""
News Action — live headlines from BBC, CNBC, NYT, Al Jazeera (no API key needed).
"""

import urllib.request
import xml.etree.ElementTree as ET
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from actions.base import ActionModule
from utils.logger import get_logger

log = get_logger(__name__)

FEEDS = [
    ("BBC",     "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("CNBC",    "https://www.cnbc.com/id/100727362/device/rss/rss.html"),
    ("NYT",     "https://rss.nytimes.com/services/xml/rss/nyt/World.xml"),
    ("ALJAZ",   "https://www.aljazeera.com/xml/rss/all.xml"),
]


def _fetch_feed(source, url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Nova/6.0"})
        with urllib.request.urlopen(req, timeout=5) as r:
            root = ET.fromstring(r.read())
        items = []
        for item in root.findall(".//item")[:3]:
            title = item.findtext("title") or ""
            desc  = re.sub(r"<[^>]+>", "", item.findtext("description") or "").strip()
            if title:
                items.append(f"[{source}] {title}. {desc[:120]}")
        return items
    except Exception as e:
        log.warning(f"Feed {source} failed: {e}")
        return []


class NewsAction(ActionModule):
    def execute(self, action: str, params: dict) -> str:
        if action != "get_news":
            return ""
        all_headlines = []
        with ThreadPoolExecutor(max_workers=4) as ex:
            futures = {ex.submit(_fetch_feed, src, url): src for src, url in FEEDS}
            for f in as_completed(futures):
                all_headlines.extend(f.result())
        if not all_headlines:
            return "News feeds are unreachable right now."
        briefing = " ... ".join(all_headlines[:6])
        log.info(f"News briefing: {len(all_headlines)} headlines fetched")
        return f"Here are the latest headlines. {briefing}"
