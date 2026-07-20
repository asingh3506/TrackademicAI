"""
Reddit adapter — pulls top posts from university subreddits.
Public JSON API, no auth required, CORS-friendly.
Data source for: Insighter
"""
import math
import httpx
from datetime import datetime

HEADERS = {"User-Agent": "Trackademic/1.0 (university AI agent platform; contact: open-source)"}

CATEGORIES = {
    "parking": {
        "name": "Parking & Transportation",
        "keywords": ["parking", "permit", "ticket", "tow", "towed", "garage", "lot",
                     "decal", "meter", "citation", "fine", "violation"],
        "icon": "🅿️"
    },
    "housing": {
        "name": "Campus Housing",
        "keywords": ["dorm", "mold", "housing", "maintenance", "roommate", "resident",
                     "hvac", "air conditioning", "heat", "roach", "mouse", "pest",
                     "elevator", "flooding", "leak", "bed bug", "residence hall"],
        "icon": "🏠"
    },
    "transit": {
        "name": "Campus Transit",
        "keywords": ["bus", "shuttle", "route", "late", "stop", "transit", "ride",
                     "arrival", "tracking", "delay", "driver", "overcrowded", "nextbus",
                     "transloc", "campus connector"],
        "icon": "🚌"
    },
    "dining": {
        "name": "Dining Services",
        "keywords": ["dining", "food", "meal", "swipe", "cafeteria", "menu",
                     "dining hall", "eat", "lunch", "dinner", "breakfast", "vegan",
                     "halal", "allergen", "raw", "meal plan", "nutrislice"],
        "icon": "🍽️"
    },
    "registration": {
        "name": "Course Registration",
        "keywords": ["register", "registration", "class", "course", "waitlist", "seat",
                     "add drop", "schedule", "section", "closed", "full", "crash",
                     "enrollment", "degree audit"],
        "icon": "💻"
    },
    "safety": {
        "name": "Campus Safety",
        "keywords": ["safe", "crime", "assault", "theft", "stolen", "security",
                     "police", "dark", "walk", "alert", "emergency", "robbery",
                     "break-in", "clery", "rave", "lockdown"],
        "icon": "🔒"
    },
    "wifi": {
        "name": "Campus IT & WiFi",
        "keywords": ["wifi", "wi-fi", "internet", "network", "it ", "vpn", "down",
                     "outage", "slow", "connection", "eduroam", "bandwidth"],
        "icon": "📶"
    },
    "admin": {
        "name": "Administration & Finance",
        "keywords": ["financial aid", "bursar", "registrar", "administration",
                     "tuition", "fee", "refund", "billing", "scholarship",
                     "financial", "fafsa", "aid", "bursar"],
        "icon": "🏛️"
    },
}


def categorize_post(title: str, selftext: str) -> list:
    text = (title + " " + selftext).lower()
    matched = [key for key, cat in CATEGORIES.items()
               if any(kw in text for kw in cat["keywords"])]
    return matched or ["other"]


def compute_notoriety(posts: list) -> int:
    """Normalize engagement to 0–100 score."""
    if not posts:
        return 0
    total = sum(p["score"] + p["num_comments"] * 2 for p in posts)
    return min(100, int(math.log1p(total) * 8))


async def fetch_top(subreddit: str, timeframe: str = "month", limit: int = 100) -> list:
    url = f"https://www.reddit.com/r/{subreddit}/top.json?limit={limit}&t={timeframe}"
    async with httpx.AsyncClient(headers=HEADERS, timeout=15.0, follow_redirects=True) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    posts = []
    for child in resp.json().get("data", {}).get("children", []):
        p = child["data"]
        posts.append({
            "id": p.get("id"),
            "title": p.get("title", ""),
            "text": (p.get("selftext") or "")[:600],
            "score": p.get("score", 0),
            "num_comments": p.get("num_comments", 0),
            "url": "https://reddit.com" + p.get("permalink", ""),
            "created_utc": datetime.utcfromtimestamp(p.get("created_utc", 0)).isoformat(),
            "categories": categorize_post(p.get("title", ""), p.get("selftext") or ""),
        })
    return posts


async def build_insighter_report(subreddit: str) -> dict:
    posts = await fetch_top(subreddit, timeframe="month", limit=100)

    category_posts: dict = {k: [] for k in CATEGORIES}
    for post in posts:
        for cat in post["categories"]:
            category_posts.setdefault(cat, []).append(post)

    notoriety = []
    for key, meta in CATEGORIES.items():
        cat_p = category_posts.get(key, [])
        notoriety.append({
            "id": key,
            "name": meta["name"],
            "icon": meta["icon"],
            "score": compute_notoriety(cat_p),
            "post_count": len(cat_p),
            "total_upvotes": sum(p["score"] for p in cat_p),
        })
    notoriety.sort(key=lambda x: x["score"], reverse=True)

    testimonies = []
    for key, cat_posts in category_posts.items():
        if not cat_posts:
            continue
        top = max(cat_posts, key=lambda p: p["score"] + p["num_comments"])
        testimonies.append({
            "category": key,
            "category_name": CATEGORIES.get(key, {}).get("name", key),
            "title": top["title"],
            "text": top["text"] or top["title"],
            "score": top["score"],
            "url": top["url"],
            "date": top["created_utc"][:10],
        })

    return {
        "subreddit": subreddit,
        "pulled_at": datetime.utcnow().isoformat() + "Z",
        "total_posts_analyzed": len(posts),
        "notoriety": notoriety,
        "testimonies": testimonies,
    }
