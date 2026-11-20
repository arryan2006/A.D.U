"""The decision-maker. Turns ANY spoken command into an action.

Two modes:
  - llm_agent()  : Gemini understands free speech and controls your device. (DEFAULT)
  - rule_based() : tiny keyword fallback used only if no API key is set.
"""
import json
import re
import requests
import config
from core import skills


def _system_prompt():
    return (
        f"You are {config.ASSISTANT_NAME}, a helpful home voice assistant running on the user's "
        f"own computer. The user has authorised you to control this device. "
        f"Their home city is {config.HOME_CITY}.\n"
        f"Use tools to open/close apps, open websites, get time/date, weather, news, or search. "
        f"For general knowledge, math, or conversation: answer directly.\n"
        f"Replies will be spoken aloud — keep them to 1-3 short natural sentences. No markdown."
    )


def llm_agent(command):
    if config.LLM_PROVIDER == "groq":
        return groq_agent(command)
    return gemini_agent(command)


# =========================================================
# Groq (OpenAI-compatible API, called with plain `requests`)
# =========================================================
_GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


def _tool(name, desc, params=None):
    props = {p: {"type": "string", "description": d} for p, d in (params or {}).items()}
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": list(props)},
    }}


_GROQ_TOOLS = [
    _tool("open_app", "Open or launch an app on this computer, e.g. Safari, Spotify, Google Chrome.",
          {"name": "The app's name as macOS/Windows knows it"}),
    _tool("close_app", "Close or quit a running app on this computer.", {"name": "The app's name"}),
    _tool("open_website", "Open a website or URL in the default browser.", {"url": "The URL or domain"}),
    _tool("weather", "Get current weather for a city.", {"city": "City name"}),
    _tool("news", "Get today's top news headlines."),
    _tool("get_time", "Get the current local time on this computer."),
    _tool("get_date", "Get today's date."),
    _tool("web_search", "Search the web — opens the browser with Google results.", {"query": "Search query"}),
]

_SKILLS = {
    "open_app": lambda a: skills.open_app(a.get("name", "")),
    "close_app": lambda a: skills.close_app(a.get("name", "")),
    "open_website": lambda a: skills.open_website(a.get("url", "")),
    "weather": lambda a: skills.weather(a.get("city") or config.HOME_CITY),
    "news": lambda a: skills.news(),
    "get_time": lambda a: skills.get_time(),
    "get_date": lambda a: skills.get_date(),
    "web_search": lambda a: skills.web_search(a.get("query", "")),
}


def groq_agent(command):
    messages = [{"role": "system", "content": _system_prompt()},
                {"role": "user", "content": command}]
    headers = {"Authorization": f"Bearer {config.GROQ_API_KEY}"}
    try:
        for _ in range(8):
            r = requests.post(_GROQ_URL, headers=headers, timeout=30, json={
                "model": config.GROQ_MODEL, "messages": messages,
                "tools": _GROQ_TOOLS, "tool_choice": "auto", "temperature": 0.3,
            })
            if r.status_code == 401:
                return "Your Groq API key looks invalid. Check GROQ_API_KEY in the .env file."
            if r.status_code == 429:
                return "Groq rate limit reached. Wait a minute and try again."
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            if not calls:
                return (msg.get("content") or "Done.").strip()
            messages.append({"role": "assistant", "content": msg.get("content") or "",
                             "tool_calls": calls})
            for call in calls:
                fn = call["function"]["name"]
                try:
                    args = json.loads(call["function"].get("arguments") or "{}")
                except ValueError:
                    args = {}
                handler = _SKILLS.get(fn)
                result = handler(args) if handler else f"Unknown tool {fn}"
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": str(result)})
        return "Done."
    except Exception as e:
        return f"Something went wrong: {e}"


# =========================================================
# Gemini
# =========================================================
def gemini_agent(command):
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=config.GEMINI_API_KEY)

    # Define tools as plain Python functions with docstrings.
    # The SDK reads the signature + docstring to build the schema automatically.
    def open_app(name: str) -> str:
        """Open or launch an app on this computer, e.g. chrome, spotify, notepad."""
        return skills.open_app(name)

    def close_app(name: str) -> str:
        """Close or quit a running app on this computer."""
        return skills.close_app(name)

    def open_website(url: str) -> str:
        """Open a website or URL in the default browser."""
        return skills.open_website(url)

    def weather(city: str) -> str:
        """Get current weather for a city."""
        return skills.weather(city)

    def news() -> str:
        """Get today's top news headlines."""
        return skills.news()

    def get_time() -> str:
        """Get the current local time on this computer."""
        return skills.get_time()

    def get_date() -> str:
        """Get today's date."""
        return skills.get_date()

    def web_search(query: str) -> str:
        """Search the web for a query — opens the browser with Google results."""
        return skills.web_search(query)

    system = _system_prompt()

    all_tools = [open_app, close_app, open_website, weather, news, get_time, get_date, web_search]

    try:
        # Automatic function calling: the SDK calls our Python functions itself,
        # loops until Gemini is done, and returns the final text response.
        chat = client.chats.create(
            model=config.GEMINI_MODEL,
            config=types.GenerateContentConfig(
                system_instruction=system,
                tools=all_tools,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(
                    disable=False,
                    maximum_remote_calls=8,
                ),
            ),
        )
        response = chat.send_message(command)
        return response.text.strip() or "Done."

    except Exception as e:
        msg = str(e)
        if "429" in msg or "quota" in msg.lower() or "rate" in msg.lower():
            return (
                "Gemini quota exceeded. Either wait a few minutes and retry, "
                "or go to aistudio.google.com to check your free-tier limits. "
                "You can also try setting LLM_MODEL to 'gemini-1.5-flash' in config.py."
            )
        if "api_key" in msg.lower() or "invalid" in msg.lower() or "permission" in msg.lower():
            return "Your API key looks invalid. Check GEMINI_API_KEY in config.py."
        return f"Something went wrong: {e}"


# =========================================================
# Tiny fallback — used only if no API key is set
# =========================================================
def rule_based(command):
    c = command.lower().strip()
    if c.startswith(("open ", "launch ")):
        return skills.open_app(re.sub(r"^(open|launch)\s+", "", c))
    if c.startswith(("close ", "quit ", "kill ")):
        return skills.close_app(re.sub(r"^(close|quit|kill)\s+", "", c))
    if "weather" in c:
        m = re.search(r"weather(?:\s+(?:in|at|for))?\s+(.+)", c)
        return skills.weather(m.group(1).strip() if m else config.HOME_CITY)
    if "news" in c or "headlines" in c:
        return skills.news()
    if "time" in c:
        return skills.get_time()
    if "date" in c or "what day" in c:
        return skills.get_date()
    if c.startswith(("who is", "who was", "what is", "what are")) or "tell me about" in c:
        return skills.wiki(re.sub(r"^(who is|who was|what is|what are)\s+|tell me about\s+", "", c))
    if "search" in c or "google" in c:
        return skills.web_search(re.sub(r"\b(search|google|for)\b", "", c).strip())
    return ("Basic mode: try 'open chrome', 'weather in Delhi', or 'what is AI'. "
            "Add a GEMINI_API_KEY in config.py to unlock full command handling.")