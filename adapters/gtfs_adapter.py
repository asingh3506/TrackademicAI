"""
GTFS adapter — parses General Transit Feed Specification data.
Standard used by most university bus systems worldwide.
Static schedule + optional GTFS-Realtime for live positions.
Data source for: Navigatrix
"""
import io
import csv
import zipfile
import httpx
from datetime import datetime, date

HEADERS = {"User-Agent": "Trackademic/1.0"}


async def fetch_gtfs_static(feed_url: str) -> dict:
    """Download and parse a GTFS static zip, returning routes and stops."""
    async with httpx.AsyncClient(headers=HEADERS, timeout=30.0, follow_redirects=True) as client:
        resp = await client.get(feed_url)
        resp.raise_for_status()

    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    names = zf.namelist()

    def read_csv(filename):
        if filename not in names:
            return []
        with zf.open(filename) as f:
            return list(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig")))

    routes = [
        {
            "id": r.get("route_id"),
            "short_name": r.get("route_short_name"),
            "long_name": r.get("route_long_name"),
            "color": "#" + (r.get("route_color") or "7C3AED"),
            "type": r.get("route_type"),
        }
        for r in read_csv("routes.txt")
    ]

    stops = [
        {
            "id": s.get("stop_id"),
            "name": s.get("stop_name"),
            "lat": _safe_float(s.get("stop_lat")),
            "lng": _safe_float(s.get("stop_lon")),
            "code": s.get("stop_code"),
        }
        for s in read_csv("stops.txt")
    ]

    # Today's service calendar
    today_str = date.today().strftime("%Y%m%d")
    day_name = date.today().strftime("%A").lower()
    active_service_ids = set()
    for cal in read_csv("calendar.txt"):
        if cal.get("start_date", "0") <= today_str <= cal.get("end_date", "99999999"):
            if cal.get(day_name, "0") == "1":
                active_service_ids.add(cal["service_id"])

    return {
        "fetched_at": datetime.utcnow().isoformat() + "Z",
        "routes": routes,
        "stops": stops[:200],  # cap for response size
        "active_service_ids": list(active_service_ids),
        "total_stops": len(stops),
        "total_routes": len(routes),
    }


async def fetch_gtfs_realtime(realtime_url: str) -> list:
    """Fetch GTFS-Realtime vehicle positions. Returns list of vehicle dicts."""
    try:
        from google.transit import gtfs_realtime_pb2
        async with httpx.AsyncClient(headers=HEADERS, timeout=10.0) as client:
            resp = await client.get(realtime_url)
            resp.raise_for_status()
        feed = gtfs_realtime_pb2.FeedMessage()
        feed.ParseFromString(resp.content)
        vehicles = []
        for entity in feed.entity:
            if entity.HasField("vehicle"):
                v = entity.vehicle
                vehicles.append({
                    "id": entity.id,
                    "route_id": v.trip.route_id,
                    "lat": v.position.latitude,
                    "lng": v.position.longitude,
                    "bearing": v.position.bearing,
                    "speed": v.position.speed,
                    "timestamp": v.timestamp,
                })
        return vehicles
    except ImportError:
        return []
    except Exception:
        return []


def _safe_float(val):
    try:
        return float(val)
    except (TypeError, ValueError):
        return None
