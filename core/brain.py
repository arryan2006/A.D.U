"""The decision-maker. Turns ANY spoken command into an action.

Two modes:
  - llm_agent()  : Gemini understands free speech and controls your device. (DEFAULT)
  - rule_based() : tiny keyword fallback used only if no API key is set.
"""
import re
import config
from core import skills


def llm_agent(command):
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

    system = (
        f"You are {config.ASSISTANT_NAME}, a helpful home voice assistant running on the user's "
        f"own computer. The user has authorised you to control this device. "
        f"Their home city is {config.HOME_CITY}.\n"
        f"Use tools to open/close apps, open websites, get time/date, weather, news, or search. "
        f"For general knowledge, math, or conversation: answer directly.\n"
        f"Replies will be spoken aloud — keep them to 1-3 short natural sentences. No markdown."
    )

    all_tools = [open_app, close_app, open_website, weather, news, get_time, get_date, web_search]

    try:
        # Automatic function calling: the SDK calls our Python functions itself,
        # loops until Gemini is done, and returns the final text response.
        chat = client.chats.create(
            model=config.LLM_MODEL,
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