"""
Weather adapter — OpenWeatherMap API + NOAA NWS fallback (free, no key).
Data source for: Navigatrix, NiteGuide
"""
import httpx
from datetime import datetime

OWM_BASE = "https://api.openweathermap.org/data/2.5"
NWS_BASE = "https://api.weather.gov"


async def fetch_current_owm(lat: float, lng: float, api_key: str) -> dict:
    """OpenWeatherMap current weather (requires API key — free tier available)."""
    url = f"{OWM_BASE}/weather?lat={lat}&lon={lng}&appid={api_key}&units=imperial"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(url)
        resp.raise_for_status()
    d = resp.json()
    return {
        "temp_f": d["main"]["temp"],
        "feels_like_f": d["main"]["feels_like"],
        "humidity": d["main"]["humidity"],
        "description": d["weather"][0]["description"],
        "icon": d["weather"][0]["icon"],
        "wind_mph": round(d["wind"]["speed"], 1),
        "visibility_miles": round(d.get("visibility", 10000) / 1609, 1),
        "sunrise": datetime.utcfromtimestamp(d["sys"]["sunrise"]).strftime("%I:%M %p"),
        "sunset": datetime.utcfromtimestamp(d["sys"]["sunset"]).strftime("%I:%M %p"),
        "source": "OpenWeatherMap",
    }


async def fetch_current_nws(lat: float, lng: float) -> dict:
    """NOAA NWS — completely free, no API key, US only."""
    async with httpx.AsyncClient(
        timeout=10.0,
        headers={"User-Agent": "Trackademic/1.0 (open-source university app)"},
        follow_redirects=True
    ) as client:
        # Step 1: Get grid point
        point_resp = await client.get(f"{NWS_BASE}/points/{lat},{lng}")
        point_resp.raise_for_status()
        point_data = point_resp.json()
        forecast_url = point_data["properties"]["forecast"]
        hourly_url = point_data["properties"]["forecastHourly"]

        # Step 2: Get hourly forecast
        hourly_resp = await client.get(hourly_url)
        hourly_resp.raise_for_status()
        hourly = hourly_resp.json()["properties"]["periods"]

    now = hourly[0]
    return {
        "temp_f": now["temperature"],
        "feels_like_f": None,
        "humidity": now.get("relativeHumidity", {}).get("value"),
        "description": now["shortForecast"],
        "icon": now["icon"],
        "wind_mph": now.get("windSpeed", ""),
        "wind_direction": now.get("windDirection", ""),
        "is_daytime": now["isDaytime"],
        "forecast_url": forecast_url,
        "next_periods": [
            {"name": p["name"], "temp_f": p["temperature"], "forecast": p["shortForecast"]}
            for p in hourly[1:7]
        ],
        "source": "NOAA NWS",
    }


async def fetch_weather(lat: float, lng: float, owm_key: str | None = None) -> dict:
    """Try OWM if key provided, fall back to NWS."""
    if owm_key:
        try:
            return await fetch_current_owm(lat, lng, owm_key)
        except Exception:
            pass
    return await fetch_current_nws(lat, lng)
