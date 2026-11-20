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
#
# Keys can also live in a local `.env` file next to this one (git-ignored):
#   GROQ_API_KEY=gsk_...
#   GEMINI_API_KEY=AIza...


def _load_dotenv():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            os.environ.setdefault(k, v.strip().strip('"').strip("'"))


_load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")

# Groq keys start with "gsk_" — accept one even if it was saved as GEMINI_API_KEY.
if not GROQ_API_KEY and GEMINI_API_KEY.startswith("gsk_"):
    GROQ_API_KEY, GEMINI_API_KEY = GEMINI_API_KEY, ""

# "groq" or "gemini" — picked automatically from whichever key is present.
LLM_PROVIDER = os.getenv("LLM_PROVIDER") or ("groq" if GROQ_API_KEY else "gemini")
LLM_KEY = GROQ_API_KEY if LLM_PROVIDER == "groq" else GEMINI_API_KEY

GEMINI_MODEL = "gemini-2.5-flash"           # free tier, latest stable
GROQ_MODEL = "openai/gpt-oss-120b"          # supports tool calling on Groq
LLM_MODEL = GROQ_MODEL if LLM_PROVIDER == "groq" else GEMINI_MODEL
