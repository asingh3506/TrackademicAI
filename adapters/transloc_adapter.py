"""
Transloc adapter — real-time transit data.
Transloc is deployed at ~200 US university campuses.
Public API (RapidAPI key optional for higher rate limits).
Data source for: Navigatrix
"""
import httpx
from datetime import datetime

BASE = "https://transloc-api-1-2.p.rapidapi.com"


async def fetch_agencies(api_key: str | None = None) -> list:
    """List all Transloc agencies. Without key, uses open endpoints."""
    # Open endpoint (no key required, lower rate limit)
    url = "https://feeds.transloc.com/3/agencies"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, headers={"User-Agent": "Trackademic/1.0"})
        resp.raise_for_status()
    data = resp.json()
    return data.get("agencies", [])


async def fetch_routes(agency_id: str, api_key: str | None = None) -> list:
    url = f"https://feeds.transloc.com/3/routes?agencies={agency_id}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, headers={"User-Agent": "Trackademic/1.0"})
        resp.raise_for_status()
    data = resp.json()
    routes = []
    for r in data.get("routes", []):
        routes.append({
            "id": r.get("id"),
            "name": r.get("long_name") or r.get("short_name"),
            "short_name": r.get("short_name"),
            "color": r.get("color", "7C3AED"),
            "is_active": r.get("is_active", False),
        })
    return routes


async def fetch_vehicles(agency_id: str, api_key: str | None = None) -> list:
    """Live vehicle positions for a Transloc agency."""
    url = f"https://feeds.transloc.com/3/vehicle_statuses?agencies={agency_id}&include_arrivals=true"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, headers={"User-Agent": "Trackademic/1.0"})
        resp.raise_for_status()
    data = resp.json()
    vehicles = []
    for v in data.get("vehicles", []):
        vehicles.append({
            "id": v.get("id"),
            "call_name": v.get("call_name"),
            "route_id": v.get("route_id"),
            "lat": v.get("position", {}).get("lat"),
            "lng": v.get("position", {}).get("lng"),
            "heading": v.get("heading"),
            "speed": v.get("speed"),
            "passenger_load": v.get("passenger_load"),
            "last_updated": v.get("last_updated_on"),
        })
    return vehicles


async def fetch_stops(agency_id: str) -> list:
    url = f"https://feeds.transloc.com/3/stops?agencies={agency_id}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, headers={"User-Agent": "Trackademic/1.0"})
        resp.raise_for_status()
    data = resp.json()
    stops = []
    for s in data.get("stops", []):
        stops.append({
            "id": s.get("id"),
            "name": s.get("name"),
            "lat": s.get("location", {}).get("lat"),
            "lng": s.get("location", {}).get("lng"),
            "routes": s.get("routes", []),
        })
    return stops


async def fetch_arrivals(agency_id: str, stop_id: str) -> list:
    """Predicted arrival times at a specific stop."""
    url = f"https://feeds.transloc.com/3/arrivals?agencies={agency_id}&stops={stop_id}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url, headers={"User-Agent": "Trackademic/1.0"})
        resp.raise_for_status()
    data = resp.json()
    arrivals = []
    for entry in data.get("arrivals", []):
        for arrival in entry.get("arrivals", []):
            arrivals.append({
                "stop_id": stop_id,
                "route_id": entry.get("route_id"),
                "arrival_at": arrival.get("arrival_at"),
                "vehicle_id": arrival.get("vehicle_id"),
                "type": arrival.get("type"),
            })
    arrivals.sort(key=lambda x: x.get("arrival_at") or "")
    return arrivals
