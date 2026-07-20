"""
server.py — Trackademic FastAPI backend
Canvas credentials prompted at startup, held in memory only, never written to disk.
GEMINI_API_KEY read from environment only.

Canvas endpoints:
  GET /courses  /assignments  /assignments/upcoming  /announcements  /grades  /files  /summary  /toc
  POST /refresh /gemini

Public agent endpoints (no auth):
  GET /api/health
  GET /api/universities
  GET /api/insighter?university_id=umd
  GET /api/navigatrix?university_id=umd
  GET /api/nutrify?university_id=umd
  GET /api/niteguide?university_id=umd
  GET /api/studbud/public?university_id=umd&professor=Smith
  POST /api/studbud/canvas  (uses Canvas credentials)
"""

import asyncio
import getpass
import json
import os
import html as html_lib
from datetime import datetime, timezone, timedelta
from io import BytesIO
from pathlib import Path
from typing import Optional

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pypdf import PdfReader
from pptx import Presentation

from scraper import scrape_all

# --- Adapters ---
from adapters.reddit_adapter import build_insighter_report
from adapters.rss_adapter import fetch_multiple_feeds
from adapters.gtfs_adapter import fetch_gtfs_static, fetch_gtfs_realtime
from adapters.transloc_adapter import fetch_routes, fetch_vehicles, fetch_stops
from adapters.weather_adapter import fetch_weather
from adapters.nutrislice_adapter import fetch_all_menus_today
from adapters.usda_adapter import enrich_menu_items
from adapters.clery_adapter import fetch_clery_log_html, fetch_clery_log_json, analyze_incidents
from adapters.places_adapter import find_campus_services
from adapters.rmp_adapter import search_school, search_professor
from adapters.ical_adapter import fetch_academic_calendar
from adapters.parking_adapter import fetch_parking_info

# --- University config ---
_UNIS_PATH = Path(__file__).parent / "universities.json"
_UNIS: dict[str, dict] = {}
with open(_UNIS_PATH) as f:
    for u in json.load(f)["universities"]:
        _UNIS[u["id"]] = u


def _uni(university_id: str) -> dict:
    u = _UNIS.get(university_id)
    if not u:
        raise HTTPException(status_code=404, detail=f"Unknown university: '{university_id}'. Use /api/universities to list available IDs.")
    return u


# --- FastAPI app ---
app = FastAPI(
    title="Trackademic",
    description="Serves your Canvas data to AI agents. Deploy once, configure per university.",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_static_dir = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=_static_dir), name="static")

# --- In-memory Canvas cache ---
_cache: dict = {}
_cache_time: Optional[datetime] = None
_credentials: dict = {}
CACHE_TTL_MINUTES = 30


def _is_cache_fresh() -> bool:
    if not _cache or not _cache_time:
        return False
    return datetime.utcnow() - _cache_time < timedelta(minutes=CACHE_TTL_MINUTES)


def paginate(data: list, page: int, limit: int) -> dict:
    start = (page - 1) * limit
    return {
        "page": page,
        "limit": limit,
        "total_items": len(data),
        "total_pages": (len(data) + limit - 1) // limit,
        "data": data[start: start + limit],
    }


async def _ensure_data(force: bool = False):
    global _cache, _cache_time
    if not force and _is_cache_fresh():
        return
    if not _credentials:
        raise HTTPException(status_code=401, detail="Canvas credentials not loaded. Start server with --scrape flag.")
    print("[*] Running Canvas scraper...")
    data = await scrape_all(_credentials["username"], _credentials["password"])
    if "error" in data:
        raise HTTPException(status_code=401, detail=data["error"])
    _cache = data
    _cache_time = datetime.utcnow()
    print(f"[*] Cache refreshed at {_cache_time.isoformat()}Z")


# =========================================================
# Static / root
# =========================================================

@app.on_event("startup")
async def startup_event():
    print("\n[*] Trackademic is live at http://localhost:8000\n")


@app.get("/")
async def homepage():
    return FileResponse(os.path.join(_static_dir, "index.html"), media_type="text/html")


@app.get("/robots.txt")
async def robots():
    return FileResponse(os.path.join(_static_dir, "robots.txt"), media_type="text/plain")


# =========================================================
# Gemini proxy
# =========================================================

@app.post("/gemini")
async def gemini_proxy(request: Request):
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="GEMINI_API_KEY not set on server")
    body = await request.json()
    model = body.pop("model", "gemini-2.0-flash-lite")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(url, json=body)
    return JSONResponse(status_code=resp.status_code, content=resp.json())


# =========================================================
# Public API — no Canvas credentials needed
# =========================================================

@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "cache_fresh": _is_cache_fresh(),
        "last_scraped": _cache_time.isoformat() + "Z" if _cache_time else None,
        "universities": list(_UNIS.keys()),
    }


@app.get("/api/universities")
async def list_universities():
    return {
        "count": len(_UNIS),
        "universities": [
            {
                "id": u["id"],
                "name": u["name"],
                "short_name": u["short_name"],
                "city": u["location"]["city"],
                "state": u["location"]["state"],
            }
            for u in _UNIS.values()
        ],
    }


@app.get("/api/insighter")
async def insighter(university_id: str = Query("umd")):
    """
    Aggregates Reddit + RSS news for a university campus.
    Data: Reddit public JSON API, student newspaper RSS, university news RSS.
    """
    u = _uni(university_id)
    tasks = []

    if u.get("reddit"):
        tasks.append(build_insighter_report(u["reddit"]))
    else:
        tasks.append(asyncio.sleep(0))

    rss_urls = u.get("newspaper_rss", []) + u.get("news_rss", [])
    if rss_urls:
        tasks.append(fetch_multiple_feeds(rss_urls))
    else:
        tasks.append(asyncio.sleep(0))

    results = await asyncio.gather(*tasks, return_exceptions=True)
    reddit_data = results[0] if not isinstance(results[0], Exception) else {}
    rss_items = results[1] if not isinstance(results[1], Exception) else []

    return {
        "university": u["name"],
        "reddit": reddit_data,
        "news_feed": rss_items[:30],
        "pulled_at": datetime.utcnow().isoformat() + "Z",
    }


@app.get("/api/navigatrix")
async def navigatrix(university_id: str = Query("umd")):
    """
    Campus transit + weather + parking.
    Data: GTFS static, Transloc real-time, NOAA NWS weather, parking scraper.
    """
    u = _uni(university_id)
    lat, lng = u["location"]["lat"], u["location"]["lng"]
    owm_key = os.environ.get("OWM_API_KEY")

    tasks: list = [fetch_weather(lat, lng, owm_key)]

    if u.get("gtfs_url"):
        tasks.append(fetch_gtfs_static(u["gtfs_url"]))
    else:
        tasks.append(asyncio.sleep(0))

    if u.get("transloc_agency_id"):
        aid = u["transloc_agency_id"]
        tasks.append(fetch_routes(aid))
        tasks.append(fetch_vehicles(aid))
    else:
        tasks.append(asyncio.sleep(0))
        tasks.append(asyncio.sleep(0))

    if u.get("parking_url"):
        tasks.append(fetch_parking_info(u["parking_url"], u.get("parking_format") == "json"))
    else:
        tasks.append(asyncio.sleep(0))

    results = await asyncio.gather(*tasks, return_exceptions=True)

    def _ok(r):
        return r if not isinstance(r, (Exception, type(None))) else None

    return {
        "university": u["name"],
        "weather": _ok(results[0]),
        "gtfs": _ok(results[1]),
        "transloc_routes": _ok(results[2]),
        "transloc_vehicles": _ok(results[3]),
        "parking": _ok(results[4]),
        "pulled_at": datetime.utcnow().isoformat() + "Z",
    }


@app.get("/api/nutrify")
async def nutrify(university_id: str = Query("umd")):
    """
    Dining menus with nutrition data.
    Data: Nutrislice public API, USDA FoodData Central.
    """
    u = _uni(university_id)
    usda_key = os.environ.get("FDC_API_KEY", "DEMO_KEY")

    if not u.get("nutrislice_subdomain"):
        return {"university": u["name"], "error": "No Nutrislice subdomain configured", "menus": []}

    menus = await fetch_all_menus_today(u["nutrislice_subdomain"])

    # Enrich items missing calorie data via USDA
    for location in menus:
        menu = location.get("menu")
        if not menu:
            continue
        for meal_name, items in menu.get("meals", {}).items():
            enriched = await enrich_menu_items(items, usda_key)
            menu["meals"][meal_name] = enriched

    return {
        "university": u["name"],
        "date": datetime.utcnow().date().isoformat(),
        "locations": menus,
        "pulled_at": datetime.utcnow().isoformat() + "Z",
    }


@app.get("/api/niteguide")
async def niteguide(university_id: str = Query("umd")):
    """
    Campus safety + weather + late-night services.
    Data: Clery Act daily crime log, NOAA NWS, Google Places.
    """
    u = _uni(university_id)
    lat, lng = u["location"]["lat"], u["location"]["lng"]
    owm_key = os.environ.get("OWM_API_KEY")
    places_key = os.environ.get("GOOGLE_PLACES_API_KEY")

    tasks: list = [fetch_weather(lat, lng, owm_key)]

    if u.get("clery_url"):
        if u.get("clery_format") == "json":
            tasks.append(fetch_clery_log_json(u["clery_url"]))
        else:
            tasks.append(fetch_clery_log_html(u["clery_url"]))
    else:
        tasks.append(asyncio.sleep(0))

    if places_key:
        tasks.append(find_campus_services(lat, lng, places_key))
    else:
        tasks.append(asyncio.sleep(0))

    results = await asyncio.gather(*tasks, return_exceptions=True)

    def _ok(r):
        return r if not isinstance(r, (Exception, type(None))) else None

    incidents = _ok(results[1]) or []
    analysis = analyze_incidents(incidents) if incidents else {}

    return {
        "university": u["name"],
        "weather": _ok(results[0]),
        "safety": {
            "raw_incidents": incidents[:50],
            "analysis": analysis,
        },
        "campus_services": _ok(results[2]),
        "pulled_at": datetime.utcnow().isoformat() + "Z",
    }


@app.get("/api/studbud/public")
async def studbud_public(
    university_id: str = Query("umd"),
    professor: Optional[str] = Query(None, description="Professor name to look up on RMP"),
):
    """
    Academic info — academic calendar + professor ratings (public, no Canvas).
    Data: iCal academic calendar, Rate My Professor GraphQL.
    """
    u = _uni(university_id)
    tasks: list = []

    if u.get("academic_calendar_ics"):
        tasks.append(fetch_academic_calendar(u["academic_calendar_ics"]))
    else:
        tasks.append(asyncio.sleep(0))

    if professor and u.get("rmp_school_id"):
        tasks.append(search_professor(u["rmp_school_id"], professor))
    else:
        tasks.append(asyncio.sleep(0))

    results = await asyncio.gather(*tasks, return_exceptions=True)

    def _ok(r):
        return r if not isinstance(r, (Exception, type(None))) else None

    return {
        "university": u["name"],
        "academic_calendar": _ok(results[0]),
        "professor_ratings": _ok(results[1]),
        "pulled_at": datetime.utcnow().isoformat() + "Z",
    }


# =========================================================
# Canvas-authenticated endpoints (--scrape mode required)
# =========================================================

@app.get("/courses")
async def courses():
    await _ensure_data()
    return {"count": len(_cache["courses"]), "courses": _cache["courses"]}


@app.get("/assignments")
async def assignments(course_name: Optional[str] = Query(None)):
    await _ensure_data()
    data = _cache["assignments"]
    if course_name:
        data = [a for a in data if course_name.lower() in a["course"].lower()]
    return {"count": len(data), "assignments": data}


@app.get("/assignments/upcoming")
async def upcoming_assignments(days: int = Query(7)):
    await _ensure_data()
    now = datetime.now(timezone.utc)
    cutoff = now + timedelta(days=days)
    upcoming = []
    for a in _cache["assignments"]:
        due = a.get("due_at", "No due date")
        if due == "No due date":
            continue
        try:
            due_dt = datetime.strptime(due, "%a %b %d, %Y at %I:%M %p UTC").replace(tzinfo=timezone.utc)
            if now <= due_dt <= cutoff:
                upcoming.append(a)
        except Exception:
            continue
    return {"days_ahead": days, "count": len(upcoming), "assignments": upcoming}


@app.get("/announcements")
async def announcements(course_name: Optional[str] = Query(None)):
    await _ensure_data()
    data = _cache["announcements"]
    if course_name:
        data = [a for a in data if course_name.lower() in a["course"].lower()]
    return {"count": len(data), "announcements": data}


@app.get("/grades")
async def grades():
    await _ensure_data()
    return {"count": len(_cache["grades"]), "grades": _cache["grades"]}


@app.get("/files")
async def files(course_name: Optional[str] = Query(None), page: int = Query(1), limit: int = Query(20)):
    await _ensure_data()
    data = _cache["files"]
    if course_name:
        data = [f for f in data if course_name.lower() in f["course"].lower()]
    return paginate(data, page, limit)


@app.get("/files/{file_id}/text")
async def get_file_text(file_id: int):
    await _ensure_data()
    file_info = next((f for f in _cache.get("files", []) if f.get("id") == file_id), None)
    if not file_info:
        raise HTTPException(status_code=404, detail="File not found in cache")
    url = file_info.get("url")
    if not url:
        raise HTTPException(status_code=400, detail="File has no download URL")
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.get(url, follow_redirects=True)
        resp.raise_for_status()
        content = resp.content
    ext = file_info.get("name", "").lower().split(".")[-1]
    text = ""
    if ext == "pdf":
        reader = PdfReader(BytesIO(content))
        for page in reader.pages:
            text += page.extract_text() + "\n"
    elif ext == "pptx":
        prs = Presentation(BytesIO(content))
        for slide in prs.slides:
            for shape in slide.shapes:
                if hasattr(shape, "text"):
                    text += shape.text + "\n"
    else:
        text = content.decode("utf-8", errors="ignore")
    return {"id": file_id, "name": file_info.get("name"), "text": text[:50000]}


@app.get("/transcripts")
async def get_transcripts(course_name: Optional[str] = Query(None), page: int = Query(1), limit: int = Query(20)):
    await _ensure_data()
    data = _cache.get("transcripts", [])
    if course_name:
        data = [t for t in data if course_name.lower() in t["course"].lower()]
    return paginate(data, page, limit)


@app.get("/toc")
async def toc():
    await _ensure_data()
    return {
        "scraped_at": _cache.get("scraped_at", datetime.utcnow().isoformat()),
        "courses": _cache.get("courses", []),
        "counts": {
            "assignments": len(_cache.get("assignments", [])),
            "files": len(_cache.get("files", [])),
            "transcripts": len(_cache.get("transcripts", [])),
            "announcements": len(_cache.get("announcements", [])),
        },
    }


@app.get("/summary")
async def summary():
    await _ensure_data()
    now = datetime.now(timezone.utc)
    cutoff = now + timedelta(days=7)
    upcoming = []
    for a in _cache["assignments"]:
        due = a.get("due_at", "No due date")
        if due == "No due date":
            continue
        try:
            due_dt = datetime.strptime(due, "%a %b %d, %Y at %I:%M %p UTC").replace(tzinfo=timezone.utc)
            if now <= due_dt <= cutoff:
                upcoming.append(a)
        except Exception:
            continue
    return {
        "scraped_at": _cache.get("scraped_at"),
        "courses": _cache.get("courses", []),
        "upcoming_assignments_7_days": upcoming,
        "all_assignments": _cache.get("assignments", []),
        "recent_announcements": _cache.get("announcements", [])[:20],
        "grades": _cache.get("grades", []),
        "files_count": len(_cache.get("files", [])),
        "files": _cache.get("files", []),
        "transcripts": _cache.get("transcripts", []),
    }


@app.get("/website", response_class=HTMLResponse)
async def website():
    await _ensure_data()
    out = "<html><head><title>Trackademic Canvas Knowledge Base</title></head><body>\n"
    out += "<h1>Canvas Knowledge Base</h1>\n"
    out += "<h2>Assignments (Unsubmitted)</h2>\n<ul>\n"
    for a in _cache.get("assignments", []):
        if a.get("submission_state", "").lower() not in ("submitted", "graded"):
            out += f"<li><strong>{html_lib.escape(a.get('name', ''))}</strong> ({html_lib.escape(a.get('course', ''))}) — Due: {html_lib.escape(str(a.get('due_at', '')))}</li>\n"
    out += "</ul>\n"
    out += "<h2>Lecture Transcripts</h2>\n"
    for t in _cache.get("transcripts", []):
        out += f"<h3>{html_lib.escape(t.get('course', ''))} — {html_lib.escape(t.get('title', ''))}</h3>\n"
        out += f"<p>{html_lib.escape(t.get('transcript', t.get('text', '')))}</p>\n"
    out += "</body></html>"
    return out


@app.post("/refresh")
async def refresh():
    await _ensure_data(force=True)
    return {
        "status": "refreshed",
        "scraped_at": _cache.get("scraped_at"),
        "courses": len(_cache.get("courses", [])),
        "assignments": len(_cache.get("assignments", [])),
    }


# =========================================================
# Startup
# =========================================================

def prompt_credentials():
    print("\n Trackademic — Canvas Bridge")
    print("=" * 40)
    print("Credentials are held in memory only.")
    print("They are never written to disk or logged.\n")
    username = input("Canvas Username: ").strip()
    password = getpass.getpass("Password: ")
    return username, password


if __name__ == "__main__":
    import sys
    if "--scrape" in sys.argv:
        username, password = prompt_credentials()
        _credentials["username"] = username
        _credentials["password"] = password
        print("\n[*] Starting with Canvas scraping enabled.")
    else:
        print("\n[*] Starting in public-data-only mode.")
        print("[*] To enable Canvas scraping, run: python server.py --scrape")

    print("[*] Trackademic is live at http://localhost:8000")
    print("[*] Press Ctrl+C to stop.\n")

    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="warning")
