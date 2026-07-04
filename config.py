"""
Settings for your home assistant.
Edit these values — no other file needs changes to get started.
"""
import os

# ---------- General ----------
ASSISTANT_NAME = "ADU"

# Say this word to wake the assistant. Leave "" to respond to every command.
WAKE_WORD = ""

# Speech language for recognition. "en-IN", "en-US", "hi-IN", etc.
LANGUAGE = "en-IN"

# Your city — used when you just say "weather" without naming a place.
HOME_CITY = "Ambala Cantt"


# ---------- Brain ----------
# True  -> Gemini understands ANY command and controls your device. (Recommended)
# False -> tiny keyword-only fallback (open/close/weather/news/time). No key needed.
USE_LLM = True

# Free Gemini API key — get one in 30 seconds at aistudio.google.com
# Set it here directly or via environment variable:
#   Windows  : setx GEMINI_API_KEY "AIza..."   (then reopen the terminal)
#   Mac/Linux: export GEMINI_API_KEY="AIza..."
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
LLM_MODEL = "gemini-2.5-flash"   # free tier, latest stable
