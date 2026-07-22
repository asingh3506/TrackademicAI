"""
NLP adapter — sentiment analysis + grievance extraction.
Uses VADER (no API, runs locally) + keyword categorization.
No external AI needed.
"""
from collections import defaultdict
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

_vader = SentimentIntensityAnalyzer()

GRIEVANCE_CATEGORIES = {
    "Housing & Dorms": [
        "housing", "dorm", "residence hall", "roommate", "ra ", "bed bug",
        "mold", "maintenance", "room assignment", "housing lottery", "off campus",
        "lease", "landlord", "living situation", "roach", "mouse", "pest",
        "hvac", "air conditioning", "heating", "elevator", "flooded", "leak",
    ],
    "Parking & Transportation": [
        "parking", "permit", "parking ticket", "bus", "shuttle", "transit",
        "transportation", "commute", "tow", "garage", "parking spot", "drive",
        "lot ", "no parking", "parking pass", "citation", "decal", "meter",
    ],
    "Dining & Food": [
        "dining", "food", "meal plan", "cafeteria", "dining hall", "hungry",
        "menu", "vegetarian", "vegan", "allergy", "closed early", "dining hours",
        "quality", "overpriced", "swipe", "dining dollars", "food options",
        "breakfast", "lunch", "dinner", "cook", "kitchen",
    ],
    "Financial Aid & Tuition": [
        "financial aid", "fafsa", "scholarship", "loan", "tuition", "fees",
        "debt", "afford", "bursar", "bill payment", "cost of attendance",
        "grant", "refund", "financial", "money", "broke", "payment",
        "out of pocket", "expensive", "stipend", "fellowship",
    ],
    "Registration & Advising": [
        "registration", "waitlist", "advisor", "advising", "course registration",
        "credit hour", "dropped class", "major", "transfer credit", "semester",
        "enroll", "full class", "closed section", "prereq", "prerequisite",
        "degree audit", "graduation requirement", "overload", "add drop",
    ],
    "Campus Safety": [
        "safety", "crime", "theft", "assault", "robbery", "police", "campus police",
        "dark campus", "unsafe", "security", "alert", "harassment", "attack",
        "stolen", "break in", "mugging", "threat", "clery", "incident",
    ],
    "Wi-Fi & Technology": [
        "wifi", "wi-fi", "internet", "slow connection", "eduroam", "network",
        "bandwidth", "it support", "tech support", "portal", "system down",
        "website broken", "app crash", "vpn", "slow internet", "canvas", "blackboard",
        "computer lab", "software", "login", "password reset",
    ],
    "Administration & Bureaucracy": [
        "admin", "administration", "bureaucracy", "no response", "email ignored",
        "wait time", "policy", "dean", "provost", "chancellor", "president",
        "office hours", "unresponsive", "form", "slow process", "ignored",
        "registrar", "financial office", "dismissed", "complaint",
    ],
    "Mental Health & Wellness": [
        "mental health", "anxiety", "depression", "stress", "counseling",
        "therapy", "burnout", "overwhelmed", "sleep deprived", "support",
        "wellness", "health center", "caps", "suicidal", "struggling",
        "lonely", "isolated", "panic", "breakdown", "crying",
    ],
    "Academic & Grading": [
        "grade", "gpa", "exam", "unfair grade", "professor", "curve",
        "workload", "impossible", "cheating", "academic integrity",
        "midterm", "final exam", "hard class", "failing", "drop class",
        "professor bad", "lecture", "attendance policy", "curve",
    ],
    "Campus Facilities": [
        "library", "gym", "recreation", "building", "classroom", "lab",
        "study space", "restroom", "bathroom", "printer", "facility",
        "renovations", "construction", "closed", "broken", "dirty",
        "overcrowded", "noise", "study room", "lounge",
    ],
    "Student Life & Involvement": [
        "club", "organization", "greek", "fraternity", "sorority", "event",
        "social", "party", "tailgate", "game day", "spirit",
        "diversity", "inclusion", "discrimination", "protest", "rally",
        "community", "campus culture", "bored", "nothing to do",
    ],
    "Internship & Career": [
        "internship", "job", "career", "recruit", "hiring", "interview",
        "career center", "resume", "networking", "job fair", "offer",
        "co-op", "work study", "employment", "post-grad", "salary",
    ],
    "Health Services": [
        "health center", "doctor", "nurse", "sick", "appointment", "clinic",
        "hospital", "urgent care", "insurance", "copay", "prescription",
        "wait list", "healthcare", "covid", "flu", "immunization",
    ],
}


def sentiment(text: str) -> dict:
    return _vader.polarity_scores(str(text or ""))


_EXTENDED_KEYWORDS = {
    "Academic & Grading": [
        "class","course","study","test","assignment","homework","syllabus",
        "lecture","prof","teach","semester","credit","degree","major","minor",
        "tutor","research","thesis","dissertation","lab report","quiz",
    ],
    "Mental Health & Wellness": [
        "mental","health","stress","anxious","depress","overwhelm","burnout",
        "exhaust","struggle","help","cope","lonely","isolat","panic","crisis",
    ],
    "Campus Facilities": [
        "build","room","space","hall","center","lab","lounge","study",
        "open","close","crowded","chair","desk","table","bathroom","elevator",
    ],
    "Housing & Dorms": [
        "live","room","roommat","sleep","bed","night","floor","suite","apartment",
        "neighbor","door","wall","quiet","loud","smell","clean","dirty",
    ],
    "Administration & Bureaucracy": [
        "email","office","response","policy","rule","process","wait","slow",
        "department","staff","employ","contact","reach","form","submit","request",
    ],
    "Financial Aid & Tuition": [
        "pay","cost","price","expens","money","afford","budget","income",
        "aid","fund","work","earn","save","debt","borrow","invest",
    ],
    "Student Life & Involvement": [
        "event","meet","social","people","friend","group","club","activ",
        "community","campus life","weekend","hang","join","fun","experience",
    ],
    "Internship & Career": [
        "job","work","intern","hire","employ","career","profession","company",
        "interview","resume","skill","graduate","future","opportun","network",
    ],
}


def categorize(title: str, body: str = "") -> list:
    text = (title + " " + body).lower()

    # Pass 1: exact keyword match against primary categories
    matched = [cat for cat, kws in GRIEVANCE_CATEGORIES.items() if any(kw in text for kw in kws)]
    if matched:
        return matched[:2]

    # Pass 2: partial/stem match against extended keyword list
    matched2 = []
    for cat, stems in _EXTENDED_KEYWORDS.items():
        if any(stem in text for stem in stems):
            matched2.append(cat)
    if matched2:
        # Use sentiment to pick the most relevant when multiple match
        s = sentiment(text)
        # Prefer categories that align with negativity (grievance context)
        if s["compound"] < -0.1 and "Mental Health & Wellness" in matched2:
            matched2 = ["Mental Health & Wellness"] + [c for c in matched2 if c != "Mental Health & Wellness"]
        return matched2[:2]

    # No match at all — return empty so the post is excluded from rankings
    return []


def extract_grievances(posts: list, top_n: int = 10) -> list:
    cat_posts: dict = defaultdict(list)
    cat_weight: dict = defaultdict(float)

    for post in posts:
        title = post.get("title", "")
        body = post.get("selftext") or post.get("text", "")
        score = post.get("score", 1)
        comments = post.get("num_comments", 0)
        s = sentiment(title + " " + body)

        for cat in categorize(title, body):
            cat_posts[cat].append(post)
            negativity = max(0, -s["compound"])
            cat_weight[cat] += (0.3 + negativity) * (1 + min(score, 2000) / 300 + min(comments, 500) / 100)

    results = []
    for cat in sorted(cat_weight, key=lambda x: -cat_weight[x])[:top_n]:
        posts_in_cat = cat_posts[cat]
        best = max(posts_in_cat, key=lambda p: p.get("score", 0))
        best_body = best.get("selftext") or best.get("text", "")
        best_s = sentiment(best.get("title", "") + " " + best_body)
        # url may be full (reddit adapter) or just permalink (raw Reddit JSON)
        raw_url = best.get("url") or ("https://reddit.com" + best.get("permalink", ""))
        results.append({
            "category": cat,
            "post_count": len(posts_in_cat),
            "severity": round(min(cat_weight[cat], 100), 1),
            "example": {
                "title": best.get("title", ""),
                "url": raw_url,
                "score": best.get("score", 0),
                "sentiment": round(best_s["compound"], 2),
            },
        })
    return results


def extract_testimonies(posts: list, top_n: int = 10) -> list:
    scored = []
    for post in posts:
        title = post.get("title", "")
        body = post.get("selftext") or post.get("text", "")
        score = post.get("score", 0)
        s = sentiment(title + " " + body)

        if s["compound"] < -0.05 or score > 50:
            excerpt = body[:350].strip()
            if excerpt and len(excerpt) < 10:
                excerpt = ""
            raw_url = post.get("url") or ("https://reddit.com" + post.get("permalink", ""))
            scored.append({
                "title": title,
                "excerpt": (excerpt + "…") if len(body) > 350 else excerpt,
                "url": raw_url,
                "score": score,
                "num_comments": post.get("num_comments", 0),
                "author": post.get("author", "[deleted]"),
                "subreddit": "r/" + post.get("subreddit", post.get("reddit", "")),
                "sentiment": round(s["compound"], 2),
                "label": "negative" if s["compound"] < -0.05 else "neutral",
            })

    scored.sort(key=lambda p: p["score"] * (1 + max(0, -p["sentiment"])), reverse=True)
    return scored[:top_n]
