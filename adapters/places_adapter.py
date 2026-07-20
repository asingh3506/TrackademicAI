"""
Google Places adapter — nearby services, study spots, food, campus buildings.
Requires a Google Maps API key (free tier: $200/month credit covers most hackathon usage).
Data source for: Navigatrix, NiteGuide, Nutrify
"""
import httpx

BASE = "https://maps.googleapis.com/maps/api"
HEADERS = {"User-Agent": "Trackademic/1.0"}


async def nearby_search(
    lat: float,
    lng: float,
    api_key: str,
    place_type: str = "cafe",
    radius_meters: int = 1000,
    keyword: str | None = None,
) -> list:
    """Search for places near coordinates by type."""
    params = {
        "location": f"{lat},{lng}",
        "radius": radius_meters,
        "type": place_type,
        "key": api_key,
    }
    if keyword:
        params["keyword"] = keyword

    async with httpx.AsyncClient(headers=HEADERS, timeout=10.0) as client:
        resp = await client.get(f"{BASE}/place/nearbysearch/json", params=params)
        resp.raise_for_status()

    results = []
    for p in resp.json().get("results", []):
        results.append({
            "place_id": p.get("place_id"),
            "name": p.get("name"),
            "address": p.get("vicinity"),
            "lat": p["geometry"]["location"]["lat"],
            "lng": p["geometry"]["location"]["lng"],
            "rating": p.get("rating"),
            "user_ratings_total": p.get("user_ratings_total"),
            "open_now": p.get("opening_hours", {}).get("open_now"),
            "types": p.get("types", []),
            "icon": p.get("icon"),
        })
    return results


async def place_details(place_id: str, api_key: str) -> dict:
    """Get full details for a specific place (hours, phone, website)."""
    params = {
        "place_id": place_id,
        "fields": "name,formatted_address,formatted_phone_number,website,opening_hours,rating,reviews,price_level",
        "key": api_key,
    }
    async with httpx.AsyncClient(headers=HEADERS, timeout=10.0) as client:
        resp = await client.get(f"{BASE}/place/details/json", params=params)
        resp.raise_for_status()
    result = resp.json().get("result", {})
    hours = result.get("opening_hours", {})
    return {
        "name": result.get("name"),
        "address": result.get("formatted_address"),
        "phone": result.get("formatted_phone_number"),
        "website": result.get("website"),
        "rating": result.get("rating"),
        "price_level": result.get("price_level"),
        "open_now": hours.get("open_now"),
        "weekday_hours": hours.get("weekday_text", []),
        "reviews": [
            {"rating": r.get("rating"), "text": r.get("text", "")[:200]}
            for r in result.get("reviews", [])[:3]
        ],
    }


async def find_campus_services(lat: float, lng: float, api_key: str) -> dict:
    """Return study spots, food, pharmacies, urgent care near campus center."""
    import asyncio
    categories = {
        "study_spots": ("library", None),
        "coffee": ("cafe", None),
        "food": ("restaurant", None),
        "grocery": ("grocery_or_supermarket", None),
        "pharmacy": ("pharmacy", None),
        "late_night_food": ("restaurant", "open late"),
        "urgent_care": ("hospital", "urgent care"),
    }

    async def _search(key, cfg):
        place_type, keyword = cfg
        try:
            results = await nearby_search(lat, lng, api_key, place_type, 1500, keyword)
            return key, results[:5]
        except Exception:
            return key, []

    tasks = [_search(k, v) for k, v in categories.items()]
    results_list = await asyncio.gather(*tasks)
    return dict(results_list)
