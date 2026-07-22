"""
Trackademic server — FastAPI + local Ollama (phi3:mini).
No external AI API. Runs entirely on your machine.

Start: python server.py
Visit: http://localhost:8000
"""
import asyncio, json, os
from datetime import datetime
from pathlib import Path
from typing import Optional

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from adapters.reddit_adapter import fetch_top
from adapters.rss_adapter import fetch_multiple_feeds
from adapters.nlp_adapter import extract_grievances, extract_testimonies, sentiment
from adapters.ollama_adapter import stream_chat, is_available, SYSTEM_PROMPTS
from adapters.weather_adapter import fetch_weather
from adapters.nutrislice_adapter import fetch_all_menus_today
from adapters.clery_adapter import fetch_clery_log_html, analyze_incidents
from adapters.rmp_adapter import search_professor
from adapters.ical_adapter import fetch_academic_calendar
from adapters.niche_adapter import fetch_reviews

# ── university config ──────────────────────────────────────────────────────────
_UNIS_PATH = Path(__file__).parent / "universities.json"
with open(_UNIS_PATH) as f:
    _UNI_LIST = json.load(f)["universities"]
_UNIS = {u["id"]: u for u in _UNI_LIST}

_STATIC = Path(__file__).parent / "static"

# ── app ────────────────────────────────────────────────────────────────────────
app = FastAPI(title="Trackademic", version="3.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.mount("/static", StaticFiles(directory=str(_STATIC)), name="static")


def _uni(uid: str) -> dict:
    if uid not in _UNIS:
        raise HTTPException(404, f"Unknown university id: {uid}")
    return _UNIS[uid]


# ── pages ─────────────────────────────────────────────────────────────────────
@app.get("/")
async def index():
    return FileResponse(_STATIC / "index.html", headers={"Cache-Control": "no-cache"})


# ── university list ────────────────────────────────────────────────────────────
@app.get("/api/universities")
async def universities():
    return [{"id": u["id"], "name": u["name"], "short": u["short"],
              "city": u["city"], "state": u["state"],
              "transit_url": u.get("transit_url"),
              "parking_url": u.get("parking_url"),
              "campus_map_url": u.get("campus_map_url")} for u in _UNI_LIST]


# ── insighter: analyze ─────────────────────────────────────────────────────────
@app.get("/api/insighter")
async def insighter(university_id: str = "umd"):
    u = _uni(university_id)

    # Run Reddit scrape + Niche reviews + RSS in parallel
    rss_urls = u.get("newspaper_rss", [])

    async def _reddit():
        if not u.get("reddit"):
            return []
        posts = []
        for tf in ["month", "week"]:
            try:
                posts += await fetch_top(u["reddit"], timeframe=tf, limit=100)
            except Exception:
                pass
        seen, unique = set(), []
        for p in posts:
            if p.get("id") not in seen:
                seen.add(p.get("id"))
                unique.append(p)
        return unique

    async def _niche():
        try:
            return await fetch_reviews(
                niche_slug=u.get("niche_slug", ""),
                max_reviews=30,
                university_name=u["name"],
                subreddit=u.get("reddit", ""),
            )
        except Exception:
            return []

    async def _rss():
        if not rss_urls:
            return []
        try:
            return await fetch_multiple_feeds(rss_urls, max_items=20)
        except Exception:
            return []

    try:
        reddit_posts, niche_reviews, news = await asyncio.wait_for(
            asyncio.gather(_reddit(), _niche(), _rss()),
            timeout=14.0
        )
    except asyncio.TimeoutError:
        reddit_posts, niche_reviews, news = [], [], []

    # Convert external reviews into post-like dicts for NLP pipeline
    external_as_posts = []
    for i, r in enumerate(niche_reviews):
        # Reddit RSS entries already look like posts
        if r.get("url") and r.get("subreddit"):
            external_as_posts.append({
                "id": f"rss_{i}",
                "title": r.get("title", r["text"][:120]),
                "text": r.get("selftext", r["text"]),
                "selftext": r.get("selftext", r["text"]),
                "score": r.get("score", 5),
                "num_comments": r.get("num_comments", 0),
                "url": r["url"],
                "subreddit": r["subreddit"],
                "author": "reddit_rss",
            })
        else:
            # Unigo / CC reviews
            external_as_posts.append({
                "id": f"ext_{i}",
                "title": r["text"][:120],
                "text": r["text"],
                "selftext": r["text"],
                "score": 8,
                "num_comments": 0,
                "url": r.get("url", f"https://www.unigo.com/colleges/{u.get('niche_slug','')}/reviews"),
                "subreddit": r.get("source", "reviews"),
                "author": "student_reviewer",
            })

    all_posts = reddit_posts + external_as_posts

    grievances = extract_grievances(all_posts, top_n=10)
    testimonies = extract_testimonies(all_posts, top_n=10)

    return {
        "university": u["name"],
        "reddit": u.get("reddit"),
        "niche_slug": u.get("niche_slug"),
        "total_posts_analyzed": len(all_posts),
        "reddit_posts": len(reddit_posts),
        "niche_reviews": len(niche_reviews),
        "sources": {
            "reddit": len(reddit_posts) > 0,
            "niche": len(niche_reviews) > 0,
            "rss": len(news) > 0,
        },
        "grievances": grievances,
        "testimonies": testimonies,
        "niche_raw": niche_reviews[:10],
        "news": news[:12],
        "pulled_at": datetime.utcnow().isoformat() + "Z",
    }


# ── navigatrix ─────────────────────────────────────────────────────────────────
@app.get("/api/navigatrix")
async def navigatrix(university_id: str = "umd"):
    u = _uni(university_id)
    lat, lng = u["lat"], u["lng"]
    owm_key = os.environ.get("OWM_API_KEY")

    try:
        weather, transit_posts = await asyncio.wait_for(asyncio.gather(
            fetch_weather(lat, lng, owm_key),
            fetch_top(u.get("reddit", ""), timeframe="month", limit=50) if u.get("reddit") else asyncio.sleep(0),
            return_exceptions=True
        ), timeout=12.0)
    except asyncio.TimeoutError:
        weather, transit_posts = None, []

    transit_grievances = []
    if isinstance(transit_posts, list):
        transit_posts_filtered = [p for p in transit_posts if any(
            kw in (p.get("title","") + p.get("selftext","")).lower()
            for kw in ["bus","parking","transit","commute","shuttle","parking"]
        )]
        transit_grievances = extract_testimonies(transit_posts_filtered, top_n=5)

    return {
        "university": u["name"],
        "weather": weather if not isinstance(weather, Exception) else None,
        "transit_posts": transit_grievances,
        "city": u["city"],
        "state": u["state"],
        "pulled_at": datetime.utcnow().isoformat() + "Z",
    }


# ── nutrify ────────────────────────────────────────────────────────────────────
@app.get("/api/nutrify")
async def nutrify(university_id: str = "umd"):
    u = _uni(university_id)
    menus = []
    error = None
    if u.get("nutrislice_subdomain"):
        try:
            menus = await fetch_all_menus_today(u["nutrislice_subdomain"])
        except Exception as e:
            error = str(e)

    # Also pull dining Reddit posts for context
    dining_posts = []
    if u.get("reddit"):
        try:
            all_posts = await fetch_top(u["reddit"], timeframe="month", limit=50)
            dining_posts = [p for p in all_posts if any(
                kw in (p.get("title","") + p.get("selftext","")).lower()
                for kw in ["dining","food","meal plan","cafeteria","hungry","menu"]
            )][:5]
        except Exception:
            pass

    return {
        "university": u["name"],
        "menus": menus,
        "dining_reddit": dining_posts,
        "error": error,
        "pulled_at": datetime.utcnow().isoformat() + "Z",
    }


# ── niteguide ──────────────────────────────────────────────────────────────────
@app.get("/api/niteguide")
async def niteguide(university_id: str = "umd"):
    u = _uni(university_id)
    lat, lng = u["lat"], u["lng"]
    owm_key = os.environ.get("OWM_API_KEY")

    results = await asyncio.gather(
        fetch_weather(lat, lng, owm_key),
        fetch_top(u.get("reddit",""), timeframe="month", limit=100) if u.get("reddit") else asyncio.sleep(0),
        return_exceptions=True
    )
    weather = results[0] if not isinstance(results[0], Exception) else None
    posts = results[1] if isinstance(results[1], list) else []

    safety_posts = [p for p in posts if any(
        kw in (p.get("title","") + p.get("selftext","")).lower()
        for kw in ["safety","crime","theft","assault","robbery","police","dark","unsafe","stolen","alert"]
    )]
    clery = {}
    if u.get("clery_url"):
        try:
            incidents = await fetch_clery_log_html(u["clery_url"])
            clery = analyze_incidents(incidents)
        except Exception:
            pass

    # Supplement safety posts with Niche safety reviews when Reddit is sparse
    niche_safety = []
    if len(safety_posts) < 3 and u.get("niche_slug"):
        try:
            all_niche = await fetch_reviews(u["niche_slug"], max_reviews=30)
            niche_safety = [
                {
                    "title": r["text"][:120],
                    "text": r["text"],
                    "selftext": r["text"],
                    "score": 5,
                    "num_comments": 0,
                    "url": f"https://www.niche.com/colleges/{u['niche_slug']}/reviews/",
                    "subreddit": "niche.com",
                }
                for r in all_niche
                if any(kw in r["text"].lower() for kw in
                       ["safe", "unsafe", "crime", "dark", "police", "security", "theft", "assault", "walk"])
            ][:5]
        except Exception:
            pass

    combined_safety = extract_testimonies(safety_posts + niche_safety, top_n=8)

    return {
        "university": u["name"],
        "weather": weather,
        "safety_posts": combined_safety,
        "clery": clery,
        "pulled_at": datetime.utcnow().isoformat() + "Z",
    }


# ── studbud ────────────────────────────────────────────────────────────────────
@app.get("/api/studbud")
async def studbud(university_id: str = "umd", professor: Optional[str] = None):
    u = _uni(university_id)
    profs = []
    calendar = None

    tasks = []
    if professor and u.get("id"):
        # Search RMP – need school id
        school_id = u.get("rmp_school_id")
        if school_id:
            tasks.append(search_professor(school_id, professor))
        else:
            tasks.append(asyncio.sleep(0))
    else:
        tasks.append(asyncio.sleep(0))

    if u.get("academic_calendar_ics"):
        tasks.append(fetch_academic_calendar(u["academic_calendar_ics"]))
    else:
        tasks.append(asyncio.sleep(0))

    results = await asyncio.gather(*tasks, return_exceptions=True)
    if isinstance(results[0], list):
        profs = results[0]
    if isinstance(results[1], dict):
        calendar = results[1]

    # Also grab academic Reddit posts
    acad_posts = []
    if u.get("reddit"):
        try:
            all_posts = await fetch_top(u["reddit"], timeframe="month", limit=50)
            acad_posts = [p for p in all_posts if any(
                kw in (p.get("title","") + p.get("selftext","")).lower()
                for kw in ["professor","class","grade","exam","gpa","registration","advising","course"]
            )][:5]
        except Exception:
            pass

    return {
        "university": u["name"],
        "professor_ratings": profs,
        "calendar": calendar,
        "academic_posts": acad_posts,
        "pulled_at": datetime.utcnow().isoformat() + "Z",
    }


# ── setup status ───────────────────────────────────────────────────────────────
@app.get("/api/setup/status")
async def setup_status():
    reddit_ok = bool(os.environ.get("REDDIT_CLIENT_ID") and os.environ.get("REDDIT_CLIENT_SECRET"))
    ollama_ok = await is_available()
    return {
        "reddit": reddit_ok,
        "ollama": ollama_ok,
        "missing": ([] if reddit_ok else ["REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET"])
                 + ([] if ollama_ok else ["ollama"]),
    }


# ── ollama health ──────────────────────────────────────────────────────────────
@app.get("/api/ollama/status")
async def ollama_status():
    ok = await is_available()
    return {"available": ok, "model": "phi3:mini"}


# ── streaming chat ─────────────────────────────────────────────────────────────
@app.post("/api/chat/stream")
async def chat_stream(request: Request):
    body = await request.json()
    agent = body.get("agent", "insighter")
    message = body.get("message", "").strip()
    history = body.get("history", [])          # [{role, content}, ...]
    context = body.get("context", "")          # stringified JSON of agent data

    if not message:
        raise HTTPException(400, "message is required")

    if not await is_available():
        async def err():
            yield "⚠ Ollama is not running. Start it with: ollama serve"
        return StreamingResponse(err(), media_type="text/plain")

    system = SYSTEM_PROMPTS.get(agent, SYSTEM_PROMPTS["insighter"])
    if context:
        # Keep context small so phi3:mini's 4096-token window isn't overflowed
        system += f"\n\nLive data for this session:\n{context[:1500]}"

    messages = [{"role": "system", "content": system}]
    # Include last 4 turns of history to stay within context
    for turn in history[-4:]:
        messages.append({"role": turn["role"], "content": turn["content"]})
    messages.append({"role": "user", "content": message})

    # Collect full response then return as JSON (streaming is blocked in browser sandboxes)
    try:
        full = ""
        async for token in stream_chat(messages):
            full += token
        return {"reply": full}
    except Exception as e:
        return {"reply": f"⚠ Error talking to Ollama: {e}"}


# ── run ────────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print("\nTrackademic is starting...")
    print("   Open http://localhost:8000 in your browser\n")
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="warning")
