"""
Ollama adapter — local LLM via Ollama REST API.
Runs phi3:mini (or any model) at localhost:11434.
No API key, no internet, completely free.
"""
import json
import httpx

OLLAMA_URL = "http://localhost:11434"
DEFAULT_MODEL = "phi3:mini"


async def is_available() -> bool:
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{OLLAMA_URL}/api/tags")
            return resp.status_code == 200
    except Exception:
        return False


async def chat(messages: list, model: str = DEFAULT_MODEL) -> str:
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            f"{OLLAMA_URL}/api/chat",
            json={"model": model, "messages": messages, "stream": False},
        )
        resp.raise_for_status()
        return resp.json()["message"]["content"]


async def stream_chat(messages: list, model: str = DEFAULT_MODEL):
    """
    Async generator that yields text tokens as they arrive from Ollama.
    Usage:
        async for token in stream_chat(messages):
            yield token
    """
    async with httpx.AsyncClient(timeout=120.0) as client:
        async with client.stream(
            "POST",
            f"{OLLAMA_URL}/api/chat",
            json={
                "model": model,
                "messages": messages,
                "stream": True,
                "options": {"num_predict": 300, "temperature": 0.7},
            },
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    if not data.get("done"):
                        token = data.get("message", {}).get("content", "")
                        if token:
                            yield token
                except json.JSONDecodeError:
                    continue


SYSTEM_PROMPTS = {
    "insighter": (
        "You are Insighter, a campus intelligence AI agent. "
        "You have access to real scraped data from the university's Reddit community and news feeds. "
        "Answer student questions about campus issues using ONLY the provided data. "
        "Be direct, specific, and cite the data when possible. "
        "Do not make up information not in the data. Keep answers concise."
    ),
    "navigatrix": (
        "You are Navigatrix, a campus transit and navigation AI agent. "
        "You have access to live weather, bus routes, parking, and transit data for the selected university. "
        "Help students get around campus efficiently. Be direct and practical."
    ),
    "nutrify": (
        "You are Nutrify, a campus dining AI agent. "
        "You have access to today's real dining hall menus with calorie and nutrition data. "
        "Help students make informed food choices. Mention specific menu items and their nutrition facts."
    ),
    "niteguide": (
        "You are NiteGuide, a campus safety AI agent. "
        "You have access to the university's public Clery Act crime log and current weather. "
        "Help students navigate campus safely at night. Be honest about risks but not alarmist. "
        "Always recommend official campus safety resources."
    ),
    "studbud": (
        "You are Studbud, an academic advisor AI agent. "
        "You have access to Rate My Professor data and the academic calendar. "
        "Give specific, practical academic advice. Reference professor ratings when relevant."
    ),
}
