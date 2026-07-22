"""
RSS adapter — fetches and parses RSS/Atom feeds.
Used for student newspaper articles and university official news.
Data source for: Insighter
"""
import feedparser
import httpx
from datetime import datetime
from email.utils import parsedate_to_datetime


async def fetch_feed(url: str, max_items: int = 30) -> list:
    """Fetch an RSS/Atom feed and return normalized article list."""
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(url, headers={"User-Agent": "Trackademic/1.0"})
            resp.raise_for_status()
            raw = resp.text
    except Exception as e:
        return []

    feed = feedparser.parse(raw)
    articles = []
    for entry in feed.entries[:max_items]:
        pub = entry.get("published") or entry.get("updated") or ""
        try:
            pub_dt = parsedate_to_datetime(pub).isoformat() if pub else None
        except Exception:
            pub_dt = None

        articles.append({
            "title": entry.get("title", ""),
            "summary": _strip_html(entry.get("summary") or entry.get("description") or "")[:400],
            "url": entry.get("link", ""),
            "published": pub_dt,
            "source": feed.feed.get("title", url),
        })
    return articles


def _strip_html(text: str) -> str:
    import re
    return re.sub(r"<[^>]+>", " ", text).strip()


async def fetch_multiple_feeds(urls: list, max_items: int = 30) -> list:
    """Fetch multiple RSS feeds and merge results sorted by date."""
    import asyncio
    results = await asyncio.gather(*[fetch_feed(u) for u in urls], return_exceptions=True)
    merged = []
    for r in results:
        if isinstance(r, list):
            merged.extend(r)
    merged.sort(key=lambda x: x.get("published") or "", reverse=True)
    return merged
