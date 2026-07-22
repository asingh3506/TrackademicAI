"""
Reddit adapter — scrapes old.reddit.com public HTML pages with Playwright.
No API key required. Uses a real browser to bypass bot detection.
Falls back to httpx for environments where playwright isn't installed.
"""
import asyncio
import math
import re
from datetime import datetime

from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
}

CATEGORIES = {
    "parking": {
        "name": "Parking & Transportation",
        "keywords": ["parking", "permit", "ticket", "tow", "towed", "garage",
                     "decal", "meter", "citation", "bus", "shuttle", "transit",
                     "commute", "late bus", "no parking"],
    },
    "housing": {
        "name": "Campus Housing",
        "keywords": ["dorm", "mold", "housing", "maintenance", "roommate", "resident",
                     "hvac", "air conditioning", "heat", "roach", "mouse", "pest",
                     "elevator", "flooding", "leak", "bed bug", "residence hall"],
    },
    "dining": {
        "name": "Dining Services",
        "keywords": ["dining", "food", "meal", "swipe", "cafeteria", "menu",
                     "dining hall", "eat", "lunch", "dinner", "breakfast", "vegan",
                     "halal", "allergen", "meal plan", "hungry"],
    },
    "registration": {
        "name": "Course Registration",
        "keywords": ["register", "registration", "class", "course", "waitlist", "seat",
                     "add drop", "schedule", "section", "closed", "full", "enrollment"],
    },
    "safety": {
        "name": "Campus Safety",
        "keywords": ["safe", "crime", "assault", "theft", "stolen", "security",
                     "police", "dark", "walk", "alert", "emergency", "robbery"],
    },
    "wifi": {
        "name": "Campus IT & WiFi",
        "keywords": ["wifi", "wi-fi", "internet", "network", "vpn", "down",
                     "outage", "slow", "connection", "eduroam", "bandwidth"],
    },
    "admin": {
        "name": "Administration & Finance",
        "keywords": ["financial aid", "bursar", "registrar", "administration",
                     "tuition", "fee", "refund", "billing", "scholarship",
                     "fafsa", "aid"],
    },
}


def categorize_post(title: str, selftext: str) -> list:
    text = (title + " " + selftext).lower()
    matched = [key for key, cat in CATEGORIES.items()
               if any(kw in text for kw in cat["keywords"])]
    return matched or ["other"]


def compute_notoriety(posts: list) -> int:
    if not posts:
        return 0
    total = sum(p["score"] + p["num_comments"] * 2 for p in posts)
    return min(100, int(math.log1p(total) * 8))


def _parse_old_reddit_html(html: str, subreddit: str) -> list:
    """Parse old.reddit.com listing HTML into post dicts."""
    soup = BeautifulSoup(html, "lxml")
    posts = []
    for thing in soup.select("div.thing[data-fullname]"):
        # Title lives in child <a class="title"> not as a data attribute
        title_el = thing.select_one("a.title") or thing.select_one("p.title > a")
        title = title_el.get_text(strip=True) if title_el else ""
        if not title:
            continue
        try:
            score = int(thing.get("data-score", "0"))
        except ValueError:
            score = 0
        try:
            num_comments = int(thing.get("data-comments-count", "0"))
        except ValueError:
            num_comments = 0
        permalink = thing.get("data-permalink", "")
        author = thing.get("data-author", "[deleted]")
        sub = thing.get("data-subreddit", subreddit)

        posts.append({
            "id": thing.get("data-fullname", ""),
            "title": title,
            "text": "",
            "selftext": "",
            "score": score,
            "num_comments": num_comments,
            "url": f"https://reddit.com{permalink}",
            "permalink": permalink,
            "author": author,
            "subreddit": sub,
            "created_utc": "",
            "categories": categorize_post(title, ""),
        })
    return posts


async def _fetch_with_playwright(subreddit: str, timeframe: str, limit: int) -> list:
    """Use Playwright headless browser to load old.reddit.com."""
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return []

    url = f"https://old.reddit.com/r/{subreddit}/top/?t={timeframe}&limit={limit}"
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            ctx = await browser.new_context(
                user_agent=HEADERS["User-Agent"],
                viewport={"width": 1280, "height": 800},
            )
            page = await ctx.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            # Wait for posts to appear
            try:
                await page.wait_for_selector("div.thing[data-title]", timeout=10000)
            except Exception:
                pass
            html = await page.content()
            await browser.close()
        return _parse_old_reddit_html(html, subreddit)
    except Exception:
        return []


async def _fetch_with_httpx(subreddit: str, timeframe: str, limit: int) -> list:
    """Attempt httpx first (faster, no browser needed)."""
    import httpx
    url = f"https://old.reddit.com/r/{subreddit}/top/?t={timeframe}&limit={limit}"
    try:
        async with httpx.AsyncClient(
            headers=HEADERS, timeout=20.0, follow_redirects=True
        ) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return []
            return _parse_old_reddit_html(resp.text, subreddit)
    except Exception:
        return []


async def fetch_top(subreddit: str, timeframe: str = "month", limit: int = 100) -> list:
    """
    Fetch top posts from a subreddit via old.reddit.com HTML.
    Tries httpx first (no browser overhead), falls back to Playwright.
    """
    if not subreddit:
        return []
    posts = await _fetch_with_httpx(subreddit, timeframe, limit)
    if not posts:
        posts = await _fetch_with_playwright(subreddit, timeframe, limit)
    return posts


async def build_insighter_report(subreddit: str) -> dict:
    posts = await fetch_top(subreddit, timeframe="month", limit=100)

    category_posts: dict = {}
    for post in posts:
        for cat in post["categories"]:
            category_posts.setdefault(cat, []).append(post)

    notoriety = []
    for key, meta in CATEGORIES.items():
        cat_p = category_posts.get(key, [])
        notoriety.append({
            "id": key,
            "name": meta["name"],
            "score": compute_notoriety(cat_p),
            "post_count": len(cat_p),
            "total_upvotes": sum(p["score"] for p in cat_p),
        })
    notoriety.sort(key=lambda x: x["score"], reverse=True)

    return {
        "subreddit": subreddit,
        "pulled_at": datetime.utcnow().isoformat() + "Z",
        "total_posts_analyzed": len(posts),
        "notoriety": notoriety,
    }
