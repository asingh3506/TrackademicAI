"""
Student review adapter — scrapes public sources with strict timeouts.
Uses httpx only (no Playwright — avoids 20-30s browser launch hangs).

Sources:
  - Unigo.com student reviews (httpx, 8s timeout)
  - College Confidential forum search (httpx, 8s timeout)
  - Reddit RSS feed (feedparser, 8s timeout) — most reliable
"""
import asyncio
import re
import httpx
import feedparser
from bs4 import BeautifulSoup

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)
_HEADERS = {
    "User-Agent": _UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

CATEGORY_MAP = {
    "Academics": "Academic & Grading",
    "Value": "Financial Aid & Tuition",
    "Campus": "Administration & Bureaucracy",
    "Dorms": "Housing & Dorms",
    "Food": "Dining & Food",
    "Safety": "Campus Safety",
    "Social Life": "Mental Health & Wellness",
}


async def _get(url: str, timeout: float = 8.0) -> str:
    try:
        async with httpx.AsyncClient(
            headers=_HEADERS, timeout=timeout, follow_redirects=True
        ) as c:
            r = await c.get(url)
            if r.status_code == 200:
                return r.text
    except Exception:
        pass
    return ""


# ── Reddit RSS ────────────────────────────────────────────────────────────────
async def _fetch_reddit_rss(subreddit: str) -> list:
    """Reddit RSS feeds are public and fast — no auth needed."""
    if not subreddit:
        return []
    url = f"https://www.reddit.com/r/{subreddit}/top.rss?limit=25&t=month"
    html = await _get(url, timeout=8.0)
    if not html:
        return []
    try:
        feed = feedparser.parse(html)
        reviews = []
        for entry in feed.entries[:25]:
            title = entry.get("title", "")
            summary = BeautifulSoup(
                entry.get("summary", ""), "lxml"
            ).get_text(strip=True)[:400]
            text = (title + " " + summary).strip()
            if len(text) < 20:
                continue
            reviews.append({
                "text": text[:600],
                "title": title,
                "url": entry.get("link", ""),
                "category": "Overall",
                "rating": None,
                "source": f"r/{subreddit}",
                "score": 0,
                "num_comments": 0,
                "subreddit": subreddit,
                "selftext": summary,
            })
        return reviews
    except Exception:
        return []


# ── Unigo.com ─────────────────────────────────────────────────────────────────
async def _fetch_unigo(niche_slug: str) -> list:
    url = f"https://www.unigo.com/colleges/{niche_slug}/reviews"
    html = await _get(url, timeout=8.0)
    if not html or len(html) < 500:
        return []
    soup = BeautifulSoup(html, "lxml")
    reviews = []
    for card in soup.select("[class*='review'], [class*='Review'], .testimonial"):
        body = card.select_one("[class*='body'], [class*='text'], [class*='content'], p")
        if not body:
            continue
        text = body.get_text(strip=True)
        if len(text) < 40:
            continue
        label_el = card.select_one("[class*='label'], [class*='category']")
        cat = CATEGORY_MAP.get(label_el.get_text(strip=True) if label_el else "", "Overall")
        reviews.append({"text": text[:600], "category": cat, "rating": None, "source": "unigo.com"})
    return reviews


# ── College Confidential ──────────────────────────────────────────────────────
async def _fetch_cc(university_name: str) -> list:
    q = university_name.lower().replace(" ", "+")
    url = f"https://talk.collegeconfidential.com/search?q={q}&order=latest"
    html = await _get(url, timeout=8.0)
    if not html or len(html) < 500:
        return []
    soup = BeautifulSoup(html, "lxml")
    reviews = []
    for post in soup.select(".topic-list-item, .search-result, [class*=post]"):
        title_el = post.select_one("a.title, .topic-title, a[class*=title]")
        excerpt_el = post.select_one(".topic-excerpt, p")
        title = title_el.get_text(strip=True) if title_el else ""
        excerpt = excerpt_el.get_text(strip=True) if excerpt_el else ""
        text = (title + " " + excerpt).strip()
        if len(text) < 40:
            continue
        reviews.append({"text": text[:600], "category": "Overall", "rating": None, "source": "collegeconfidential.com"})
    return reviews[:10]


# ── Public entry point ────────────────────────────────────────────────────────
async def fetch_reviews(niche_slug: str = "", max_reviews: int = 20,
                        university_name: str = "", subreddit: str = "") -> list:
    """
    Fetch student reviews from public sources with 8s per-source timeout.
    Falls back gracefully — never hangs.
    """
    tasks = []
    if subreddit:
        tasks.append(_fetch_reddit_rss(subreddit))
    if niche_slug:
        tasks.append(_fetch_unigo(niche_slug))
    if university_name:
        tasks.append(_fetch_cc(university_name))

    if not tasks:
        return []

    results = await asyncio.gather(*tasks, return_exceptions=True)
    merged = []
    for r in results:
        if isinstance(r, list):
            merged.extend(r)
    return merged[:max_reviews]
