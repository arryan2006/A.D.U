"""
ADU — Home Personal Assistant, in a single file.

RUN THE ASSISTANT (on your computer)
    python adu.py                 web UI  (http://localhost:5050, phone on same WiFi)
    python adu.py desktop         desktop window
    python adu.py voice           talk / listen in the terminal
    python adu.py text            type in the terminal

TRAIN ITS OFFLINE BRAIN (e.g. in a Kaggle notebook)
    python adu.py train --data /kaggle/input/<your-dataset>
    -> writes adu_model.json (to /kaggle/working on Kaggle)
    -> download it and put it next to adu.py; ADU loads it automatically

    Accepted datasets (a file or a whole folder of them):
      * CSV / TSV / Excel / Parquet / JSONL with a text column and a label column
        (auto-detected: text|command|utterance|sentence|query|instruction|...,
         intent|label|category|class|tag|...; override with --text-col/--label-col)
        An optional response|answer column gives ADU canned replies per label.
      * intents.json  {"intents": [{"tag", "patterns", "responses"}, ...]}
      * JSON lists of [text, label] pairs (e.g. CLINC150's data_full.json)

    Labels named like ADU's skills trigger real actions:
      open_app, close_app, open_website, web_search, wiki, weather, news,
      get_time, get_date   (aliases like "time", "search", "open" also work)
    Any other label replies with that label's responses from the dataset,
    or falls back to the online LLM if a key is set.

    python adu.py predict "open spotify"     test a trained model locally

KEYS (optional, for the online LLM brain) — put them in a `.env` file:
    GROQ_API_KEY=gsk_...        or        GEMINI_API_KEY=AIza...
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import platform
import random
import re
import socket
import subprocess
import sys
import threading
import webbrowser
import xml.etree.ElementTree as ET

try:
    HERE = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
except NameError:            # pasted into a Jupyter / Kaggle notebook cell: no __file__
    HERE = os.getcwd()
IN_NOTEBOOK = "ipykernel" in sys.modules
ON_KAGGLE = os.path.isdir("/kaggle/input")


# ═════════════════════════════════════════════════════════════════════════════
# 1. SETTINGS
# ═════════════════════════════════════════════════════════════════════════════
def _load_dotenv():
    path = os.path.join(HERE, ".env")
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


class config:
    ASSISTANT_NAME = "ADU"
    WAKE_WORD = ""                 # say this word first; "" = respond to everything
    LANGUAGE = "en-IN"             # speech language: "en-IN", "en-US", "hi-IN", ...
    HOME_CITY = "Ambala Cantt"     # used when you just say "weather"
    PORT = int(os.environ.get("ADU_PORT", 5050))   # macOS AirPlay uses 5000

    # Online LLM brain (understands anything). Set USE_LLM = False to stay offline.
    USE_LLM = True
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
    if not GROQ_API_KEY and GEMINI_API_KEY.startswith("gsk_"):   # Groq key saved under the wrong name
        GROQ_API_KEY, GEMINI_API_KEY = GEMINI_API_KEY, ""
    LLM_PROVIDER = os.getenv("LLM_PROVIDER") or ("groq" if GROQ_API_KEY else "gemini")
    LLM_KEY = GROQ_API_KEY if LLM_PROVIDER == "groq" else GEMINI_API_KEY
    GEMINI_MODEL = "gemini-2.5-flash"
    GROQ_MODEL = "openai/gpt-oss-120b"

    # Offline trained brain (see `python adu.py train`).
    MODEL_PATH = os.getenv("ADU_MODEL", os.path.join(HERE, "adu_model.json"))
    MIN_CONFIDENCE = 0.45          # below this, ask the LLM (if any) instead


# ═════════════════════════════════════════════════════════════════════════════
# 2. SKILLS — the things ADU can actually do. Each returns a sentence to speak.
# ═════════════════════════════════════════════════════════════════════════════
SYSTEM = platform.system()   # 'Windows' | 'Darwin' (mac) | 'Linux'


def open_app(name):
    name = name.strip()
    if not name:
        return "Which app?"
    try:
        if SYSTEM == "Windows":
            subprocess.Popen(f'start "" "{name}"', shell=True)
        elif SYSTEM == "Darwin":
            subprocess.Popen(["open", "-a", name])
        else:
            subprocess.Popen([name])
        return f"Opening {name}"
    except Exception:
        return f"Couldn't open {name}. Check the app name."


def close_app(name):
    import psutil
    name = name.strip().lower()
    killed = 0
    for proc in psutil.process_iter(["name"]):
        pname = (proc.info.get("name") or "").lower()
        if name and name in pname:
            try:
                proc.terminate()
                killed += 1
            except Exception:
                pass
    return f"Closed {name}" if killed else f"{name} is not running"


def open_website(url):
    url = url.strip()
    if not url.startswith("http"):
        url = "https://" + url
    webbrowser.open(url)
    return f"Opening {url}"


def web_search(query):
    query = query.strip()
    webbrowser.open(f"https://www.google.com/search?q={query.replace(' ', '+')}")
    return f"Searching the web for {query}"


def wiki(query):
    try:
        import wikipedia
        return wikipedia.summary(query.strip(), sentences=2)
    except Exception:
        return f"Couldn't find a clear answer on {query}"


def weather(city):
    import requests
    city = (city or "").strip()
    try:
        return requests.get(f"https://wttr.in/{city}?format=3", timeout=8).text.strip()
    except Exception:
        return "Weather service is unavailable right now."


def news(n=3):
    import requests
    try:
        r = requests.get("https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en", timeout=8)
        heads = [it.find("title").text for it in ET.fromstring(r.content).findall(".//item")[:n]]
        return "Top headlines. " + ". ".join(heads)
    except Exception:
        return "Couldn't fetch the news right now."


def get_time():
    return datetime.datetime.now().strftime("It's %I:%M %p")


def get_date():
    return datetime.datetime.now().strftime("Today is %A, %d %B %Y")


# ═════════════════════════════════════════════════════════════════════════════
# 3. OFFLINE BRAIN — intent model trained with `python adu.py train`
# ═════════════════════════════════════════════════════════════════════════════
SKILL_INTENTS = ["open_app", "close_app", "open_website", "web_search", "wiki",
                 "weather", "news", "get_time", "get_date"]

# Dataset label -> ADU skill. Labels are lower-cased, spaces/dashes -> "_".
INTENT_ALIASES = {
    "open": "open_app", "launch": "open_app", "launch_app": "open_app", "app_open": "open_app",
    "close": "close_app", "quit_app": "close_app", "app_close": "close_app", "kill_app": "close_app",
    "website": "open_website", "open_url": "open_website", "browse": "open_website",
    "search": "web_search", "google": "web_search", "google_search": "web_search", "qa_query": "web_search",
    "wikipedia": "wiki", "define": "wiki", "definition": "wiki", "qa_definition": "wiki", "qa_factoid": "wiki",
    "weather_query": "weather", "getweather": "weather", "get_weather": "weather",
    "news_query": "news", "headlines": "news", "get_news": "news",
    "time": "get_time", "datetime_query": "get_time", "time_query": "get_time", "current_time": "get_time",
    "date": "get_date", "date_query": "get_date", "today": "get_date",
}

# Built-in examples so a model trained on a chit-chat dataset still knows ADU's skills.
SEED_EXAMPLES = {
    "open_app": ["open chrome", "launch spotify", "start safari", "open the calculator",
                 "can you open notes", "please open whatsapp", "chrome khol do", "spotify chalao",
                 "open visual studio code", "run terminal", "fire up photoshop", "open google chrome"],
    "close_app": ["close chrome", "quit spotify", "kill safari", "close the calculator",
                  "shut down notes app", "exit whatsapp", "chrome band karo", "stop music app",
                  "terminate zoom", "close all chrome windows"],
    "open_website": ["open youtube.com", "go to github.com", "open the website amazon.in",
                     "visit wikipedia.org", "take me to gmail.com", "open instagram website",
                     "browse to netflix.com", "load reddit.com"],
    "web_search": ["search for best laptops 2026", "google cheap flights to goa", "look up python tutorials",
                   "search the web for cricket score", "find restaurants near me", "google how to cook pasta",
                   "search latest iphone price", "look up train timings"],
    "wiki": ["what is blockchain", "who is elon musk", "tell me about the taj mahal",
             "what is machine learning", "who was mahatma gandhi", "what are black holes",
             "explain photosynthesis", "who invented the telephone"],
    "weather": ["weather", "what's the weather in delhi", "how is the weather today",
                "will it rain in mumbai", "temperature outside", "weather in london",
                "mausam kaisa hai", "is it hot today", "forecast for tomorrow in pune"],
    "news": ["news", "what's the news today", "top headlines", "tell me the latest news",
             "any breaking news", "read me the headlines", "aaj ki khabar", "what's happening in the world"],
    "get_time": ["what time is it", "time please", "tell me the time", "current time",
                 "what's the time now", "kitne baje hain", "time kya hua hai", "do you know the time"],
    "get_date": ["what's the date", "what day is it today", "today's date", "which day is today",
                 "what is the date today", "aaj kya date hai", "tell me the date", "which month is it"],
}

_STRIP = {
    "open_app": r"^(please |can you |could you |hey |adu )*(open|launch|start|run|fire up|load)( up)?( the)?\s+"
                r"|^(khol|kholo|chalao|chala)( do| de| na)?\s+"
                r"|\s+(app|application)$|\s+(khol|kholo|chalao|chala)( do| de| na)?$",
    "close_app": r"^(please |can you |could you |hey |adu )*(close|quit|kill|exit|stop|terminate|shut( down)?)"
                 r"( the| all)?\s+|^(band|bandh)( karo| kar do| kr do)?\s+"
                 r"|\s+(app|application|windows?)$|\s+(band|bandh)( karo| kar do| kr do)?$",
    "web_search": r"^(please |can you |hey )*(search( the web| google)?( for)?|google|look up|find)\s+",
    "wiki": r"^(please |hey )*(what is|what are|what's|who is|who was|who invented|tell me about|explain|define)\s+(an? |the )?",
}


def _extract(intent, text):
    """Pull the argument (app name, city, query...) out of the command."""
    t = text.strip().rstrip("?.! ")
    low = t.lower()
    if intent in ("open_app", "close_app", "web_search", "wiki"):
        arg = re.sub(_STRIP[intent], "", low, flags=re.I).strip()
        if intent == "wiki" and low.startswith("who invented"):
            arg = low                                   # keep the full question
        if intent in ("open_app", "close_app"):          # keep original capitalisation
            i = low.find(arg)
            arg = t[i:i + len(arg)] if i >= 0 and arg else arg
        return arg
    if intent == "open_website":
        m = re.search(r"([\w-]+\.)+[a-z]{2,}(/\S*)?", low)
        if m:
            return m.group(0)
        words = re.sub(r"\b(open|go to|visit|browse( to)?|take me to|load|the|website|site|page)\b", "", low).split()
        return (words[0] + ".com") if words else ""
    if intent == "weather":
        m = re.search(r"\b(?:in|at|for)\s+([a-z][a-z .'-]+?)(?:\s+(?:today|tomorrow|now|tonight))?$", low)
        return m.group(1).strip() if m else config.HOME_CITY
    return ""


def _run_skill(intent, text):
    arg = _extract(intent, text)
    fn = {"open_app": open_app, "close_app": close_app, "open_website": open_website,
          "web_search": web_search, "wiki": wiki, "weather": weather}.get(intent)
    if fn:
        return fn(arg)
    return {"news": news, "get_time": get_time, "get_date": get_date}[intent]()


def _canon(label):
    k = re.sub(r"[\s\-/]+", "_", str(label).strip().lower())
    return INTENT_ALIASES.get(k, k)


# ── Portable inference: re-implements sklearn's TF-IDF + LogisticRegression ──
# so the model file is plain JSON and needs no sklearn / no matching version.
_TOKEN_RE = re.compile(r"(?u)\b\w\w+\b")
_WS_RE = re.compile(r"\s\s+")


def _word_ngrams(text, lo, hi):
    toks = _TOKEN_RE.findall(text)
    out = []
    for n in range(lo, hi + 1):
        out.extend(" ".join(toks[i:i + n]) for i in range(len(toks) - n + 1))
    return out


def _char_wb_ngrams(text, lo, hi):
    out = []
    for w in _WS_RE.sub(" ", text).split():
        w = " " + w + " "
        for n in range(lo, hi + 1):
            offset = 0
            out.append(w[offset:offset + n])
            while offset + n < len(w):
                offset += 1
                out.append(w[offset:offset + n])
            if offset == 0:
                break
    return out


class OfflineBrain:
    def __init__(self, path):
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
        self.labels = m["labels"]
        self.responses = m.get("responses", {})
        self.feats = m["features"]            # [{analyzer, ngram, vocab, idf, sublinear}]
        self.coef = m["coef"]                 # per class: {feature_index: weight}
        self.intercept = m["intercept"]
        self.meta = m.get("meta", {})
        self._offsets, off = [], 0
        for f in self.feats:
            self._offsets.append(off)
            off += len(f["idf"])
        self.coef = [{int(k): v for k, v in row.items()} for row in self.coef]

    def _vector(self, text):
        text = text.lower()
        vec = {}
        for f, base in zip(self.feats, self._offsets):
            gen = _word_ngrams if f["analyzer"] == "word" else _char_wb_ngrams
            counts = {}
            for g in gen(text, *f["ngram"]):
                j = f["vocab"].get(g)
                if j is not None:
                    counts[j] = counts.get(j, 0) + 1
            part = {}
            for j, c in counts.items():
                tf = 1 + math.log(c) if f["sublinear"] else c
                part[j] = tf * f["idf"][j]
            norm = math.sqrt(sum(v * v for v in part.values())) or 1.0
            for j, v in part.items():
                vec[base + j] = v / norm
        return vec

    def predict(self, text):
        """Return (label, confidence) — best guess and its probability."""
        x = self._vector(text)
        scores = [b + sum(v * row.get(j, 0.0) for j, v in x.items())
                  for row, b in zip(self.coef, self.intercept)]
        if len(self.labels) == 2 and len(scores) == 1:          # binary model
            p = 1 / (1 + math.exp(-scores[0]))
            return (self.labels[1], p) if p >= 0.5 else (self.labels[0], 1 - p)
        top = max(scores)
        exps = [math.exp(s - top) for s in scores]
        i = max(range(len(scores)), key=scores.__getitem__)
        return self.labels[i], exps[i] / sum(exps)


_offline = None


def offline_brain():
    """Load adu_model.json once (or return None if there isn't one)."""
    global _offline
    if _offline is None:
        _offline = False
        if os.path.exists(config.MODEL_PATH):
            try:
                _offline = OfflineBrain(config.MODEL_PATH)
                print(f"[ADU] Offline model loaded: {len(_offline.labels)} intents "
                      f"({os.path.basename(config.MODEL_PATH)})")
            except Exception as e:
                print(f"[ADU] Couldn't load {config.MODEL_PATH}: {e}")
    return _offline or None


# ═════════════════════════════════════════════════════════════════════════════
# 4. ONLINE LLM BRAINS — Groq / Gemini decide which skill to call
# ═════════════════════════════════════════════════════════════════════════════
def _system_prompt():
    return (
        f"You are {config.ASSISTANT_NAME}, a helpful home voice assistant running on the user's "
        f"own computer. The user has authorised you to control this device. "
        f"Their home city is {config.HOME_CITY}.\n"
        f"Use tools to open/close apps, open websites, get time/date, weather, news, or search. "
        f"For general knowledge, math, or conversation: answer directly.\n"
        f"Replies will be spoken aloud — keep them to 1-3 short natural sentences. No markdown."
    )


def llm_agent(command, history=None):
    """`history` = earlier turns of this chat: [{"role": "user"|"assistant", "text": ...}]."""
    history = [m for m in (history or []) if m.get("text")][-12:]
    if config.LLM_PROVIDER == "groq":
        return groq_agent(command, history)
    return gemini_agent(command, history)


def _tool(name, desc, params=None):
    props = {p: {"type": "string", "description": d} for p, d in (params or {}).items()}
    return {"type": "function", "function": {
        "name": name, "description": desc,
        "parameters": {"type": "object", "properties": props, "required": list(props)}}}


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

_TOOL_FUNCS = {
    "open_app": lambda a: open_app(a.get("name", "")),
    "close_app": lambda a: close_app(a.get("name", "")),
    "open_website": lambda a: open_website(a.get("url", "")),
    "weather": lambda a: weather(a.get("city") or config.HOME_CITY),
    "news": lambda a: news(),
    "get_time": lambda a: get_time(),
    "get_date": lambda a: get_date(),
    "web_search": lambda a: web_search(a.get("query", "")),
}


def groq_agent(command, history=()):
    import requests
    messages = [{"role": "system", "content": _system_prompt()}]
    messages += [{"role": "user" if m["role"] == "user" else "assistant", "content": m["text"]}
                 for m in history]
    messages.append({"role": "user", "content": command})
    headers = {"Authorization": f"Bearer {config.GROQ_API_KEY}"}
    try:
        for _ in range(8):
            r = requests.post("https://api.groq.com/openai/v1/chat/completions",
                              headers=headers, timeout=30, json={
                                  "model": config.GROQ_MODEL, "messages": messages,
                                  "tools": _GROQ_TOOLS, "tool_choice": "auto", "temperature": 0.3})
            if r.status_code == 401:
                return "Your Groq API key looks invalid. Check GROQ_API_KEY in the .env file."
            if r.status_code == 429:
                return "Groq rate limit reached. Wait a minute and try again."
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            if not calls:
                return (msg.get("content") or "Done.").strip()
            messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
            for call in calls:
                fn = call["function"]["name"]
                try:
                    args = json.loads(call["function"].get("arguments") or "{}")
                except ValueError:
                    args = {}
                handler = _TOOL_FUNCS.get(fn)
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": str(handler(args) if handler else f"Unknown tool {fn}")})
        return "Done."
    except Exception as e:
        return f"Something went wrong: {e}"


def gemini_agent(command, history=()):
    from google import genai
    from google.genai import types

    def _open_app(name: str) -> str:
        """Open or launch an app on this computer, e.g. chrome, spotify, notepad."""
        return open_app(name)

    def _close_app(name: str) -> str:
        """Close or quit a running app on this computer."""
        return close_app(name)

    def _open_website(url: str) -> str:
        """Open a website or URL in the default browser."""
        return open_website(url)

    def _weather(city: str) -> str:
        """Get current weather for a city."""
        return weather(city)

    def _news() -> str:
        """Get today's top news headlines."""
        return news()

    def _get_time() -> str:
        """Get the current local time on this computer."""
        return get_time()

    def _get_date() -> str:
        """Get today's date."""
        return get_date()

    def _web_search(query: str) -> str:
        """Search the web for a query — opens the browser with Google results."""
        return web_search(query)

    tools = [_open_app, _close_app, _open_website, _weather, _news, _get_time, _get_date, _web_search]
    for t in tools:
        t.__name__ = t.__name__.lstrip("_")
    try:
        chat = genai.Client(api_key=config.GEMINI_API_KEY).chats.create(
            model=config.GEMINI_MODEL,
            history=[types.Content(role="user" if m["role"] == "user" else "model",
                                   parts=[types.Part(text=m["text"])]) for m in history],
            config=types.GenerateContentConfig(
                system_instruction=_system_prompt(), tools=tools,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(
                    disable=False, maximum_remote_calls=8)))
        return chat.send_message(command).text.strip() or "Done."
    except Exception as e:
        msg = str(e).lower()
        if "429" in msg or "quota" in msg or "rate" in msg:
            return "Gemini quota exceeded. Wait a few minutes and retry, or check aistudio.google.com."
        if "api_key" in msg or "invalid" in msg or "permission" in msg:
            return "Your Gemini API key looks invalid. Check GEMINI_API_KEY in the .env file."
        return f"Something went wrong: {e}"


# ═════════════════════════════════════════════════════════════════════════════
# 5. KEYWORD FALLBACK — used when there is no model and no key
# ═════════════════════════════════════════════════════════════════════════════
def rule_based(command):
    c = command.lower().strip()
    if c.startswith(("open ", "launch ")):
        return open_app(re.sub(r"^(open|launch)\s+", "", c))
    if c.startswith(("close ", "quit ", "kill ")):
        return close_app(re.sub(r"^(close|quit|kill)\s+", "", c))
    if "weather" in c:
        m = re.search(r"weather(?:\s+(?:in|at|for))?\s+(.+)", c)
        return weather(m.group(1).strip() if m else config.HOME_CITY)
    if "news" in c or "headlines" in c:
        return news()
    if "time" in c:
        return get_time()
    if "date" in c or "what day" in c:
        return get_date()
    if c.startswith(("who is", "who was", "what is", "what are")) or "tell me about" in c:
        return wiki(re.sub(r"^(who is|who was|what is|what are)\s+|tell me about\s+", "", c))
    if "search" in c or "google" in c:
        return web_search(re.sub(r"\b(search|google|for)\b", "", c).strip())
    return ("Basic mode: try 'open chrome', 'weather in Delhi', or 'what is AI'. "
            "Train a model (python adu.py train) or add an API key to the .env file for more.")


# ═════════════════════════════════════════════════════════════════════════════
# 6. ROUTER — one function every interface calls
# ═════════════════════════════════════════════════════════════════════════════
def llm_ready():
    return config.USE_LLM and bool(config.LLM_KEY)


def brain_summary():
    parts = (["trained model"] if offline_brain() else []) + \
            ([f"{config.LLM_PROVIDER.capitalize()}"] if llm_ready() else [])
    return " + ".join(parts) if parts else "Basic mode"


def handle(command, history=None):
    """Offline model first (fast, private); LLM when unsure; keywords as last resort."""
    command = command.strip()
    if not command:
        return ""
    model = offline_brain()
    if model:
        label, conf = model.predict(command)
        label = _canon(label)
        if conf >= config.MIN_CONFIDENCE:
            if label in SKILL_INTENTS:
                return _run_skill(label, command)
            if model.responses.get(label) and not llm_ready():
                return random.choice(model.responses[label])
            if model.responses.get(label) and conf >= 0.8:
                return random.choice(model.responses[label])
    if llm_ready():
        return llm_agent(command, history)
    return rule_based(command)


# ═════════════════════════════════════════════════════════════════════════════
# 6b. CHAT HISTORY — saved on this computer in adu_chats.json
# ═════════════════════════════════════════════════════════════════════════════
class ChatStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        try:
            with open(path, encoding="utf-8") as f:
                self.chats = json.load(f)
        except (OSError, ValueError):
            self.chats = {}

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.chats, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def list(self):
        with self.lock:
            rows = [{"id": cid, "title": c["title"], "updated": c["updated"],
                     "count": len(c["messages"])} for cid, c in self.chats.items()]
        return sorted(rows, key=lambda r: r["updated"], reverse=True)

    def get(self, cid):
        with self.lock:
            c = self.chats.get(cid)
            return dict(c, id=cid, messages=list(c["messages"])) if c else None

    def add(self, cid, role, text):
        """Append a message; creates the chat when cid is None. Returns the chat id."""
        import time
        import uuid
        now = time.time()
        with self.lock:
            if not cid or cid not in self.chats:
                cid = uuid.uuid4().hex[:12]
                title = re.sub(r"\s+", " ", text).strip()
                self.chats[cid] = {"title": title[:60] + ("…" if len(title) > 60 else ""),
                                   "created": now, "updated": now, "messages": []}
            c = self.chats[cid]
            c["messages"].append({"role": role, "text": text, "ts": now})
            c["updated"] = now
            self._save()
        return cid

    def delete(self, cid):
        with self.lock:
            if self.chats.pop(cid, None) is not None:
                self._save()


# ═════════════════════════════════════════════════════════════════════════════
# 7. TRAINING — run on Kaggle (or anywhere with pandas + scikit-learn)
# ═════════════════════════════════════════════════════════════════════════════
_TEXT_COLS = ["text", "command", "utterance", "utterances", "utt", "sentence", "query", "query_text",
              "instruction", "user_input", "request",
              "input", "question", "prompt", "pattern", "patterns", "message", "phrase", "sample"]
_LABEL_COLS = ["intent", "intents", "label", "labels", "category", "class", "tag", "target",
               "action", "skill", "y"]
_RESP_COLS = ["response", "responses", "answer", "reply", "output"]
_DATA_EXT = (".csv", ".tsv", ".json", ".jsonl", ".xlsx", ".xls", ".parquet")


def _read_json_dataset(path):
    """Handle the common Kaggle JSON layouts. Returns (rows, responses)."""
    import pandas as pd
    with open(path, encoding="utf-8") as f:
        try:
            data = json.load(f)
        except ValueError:
            return pd.read_json(path, lines=True), {}
    rows, responses = [], {}
    if isinstance(data, dict) and isinstance(data.get("intents"), list):          # intents.json
        for it in data["intents"]:
            tag = it.get("tag") or it.get("intent") or it.get("label")
            for p in it.get("patterns") or it.get("text") or []:
                rows.append({"text": p, "label": tag})
            if it.get("responses"):
                responses.setdefault(str(tag), []).extend(map(str, it["responses"]))
        return pd.DataFrame(rows), responses
    if isinstance(data, dict):                                                   # CLINC-style splits
        for split, items in data.items():
            if isinstance(items, list) and items and isinstance(items[0], list) and len(items[0]) == 2:
                rows += [{"text": a, "label": b} for a, b in items]
        if rows:
            return pd.DataFrame(rows), {}
        data = next((v for v in data.values() if isinstance(v, list)), [])
    if isinstance(data, list) and data and isinstance(data[0], list) and len(data[0]) == 2:
        return pd.DataFrame([{"text": a, "label": b} for a, b in data]), {}
    return pd.DataFrame(data), {}


_MAX_JSON_BYTES = 300e6      # a single JSON document bigger than this can't be loaded safely


def _read_any(path, max_rows=None):
    """Read a data file. `max_rows` reads only the first rows, so a 100 GB
    JSONL / CSV / Parquet file is sampled instead of loaded into memory."""
    import pandas as pd
    ext = os.path.splitext(path)[1].lower()
    if ext == ".jsonl":
        return pd.read_json(path, lines=True, nrows=max_rows), {}
    if ext == ".json":
        size = os.path.getsize(path)
        if size > _MAX_JSON_BYTES:
            # Many big ".json" files are really JSON-lines (one record per line) and can be
            # sampled. A single giant document (no newline early on) can't be.
            with open(path, "rb") as f:
                head = f.read(8_000_000)
            if b"\n" not in head.rstrip(b"\n"):
                raise ValueError(f"one {size / 1e9:.1f} GB JSON document, not one record per line "
                                 f"— too large to load")
            return pd.read_json(path, lines=True, nrows=max_rows or 100_000), {}
        return _read_json_dataset(path)
    if ext in (".xlsx", ".xls"):
        return pd.read_excel(path, nrows=max_rows), {}
    if ext == ".parquet":
        if max_rows:
            import pyarrow.parquet as pq
            batch = next(pq.ParquetFile(path).iter_batches(batch_size=max_rows), None)
            return (batch.to_pandas() if batch is not None else pd.DataFrame()), {}
        return pd.read_parquet(path), {}
    sep = "\t" if ext == ".tsv" else None
    for enc in ("utf-8", "latin-1"):
        try:
            return pd.read_csv(path, sep=sep, engine="python", encoding=enc,
                               on_bad_lines="skip", nrows=max_rows), {}
        except UnicodeDecodeError:
            continue
    raise ValueError(f"Can't read {path}")


def _pick_col(df, wanted, explicit, avoid=()):
    cols = {str(c).lower().strip(): c for c in df.columns}
    if explicit:
        if explicit in df.columns:
            return explicit
        if explicit.lower() in cols:
            return cols[explicit.lower()]
        raise SystemExit(f"Column '{explicit}' not found. Columns: {list(df.columns)}")
    for w in wanted:
        if w in cols and cols[w] not in avoid:
            return cols[w]
    return None


def _detect_cols(df, text_col=None, label_col=None):
    """Find (text column, label column), or (None, None) if this isn't intent data."""
    t = _pick_col(df, _TEXT_COLS, text_col)
    l = _pick_col(df, _LABEL_COLS, label_col, avoid=(t,))
    if t is not None and l is not None:          # found by name (intent, label, ...) or given
        return t, l
    idlike = re.compile(r"(^|_)(id|url|uri|link|href|path|file|filename|hash|uuid|doi|"
                        r"source|src|date|timestamp)s?$|^unnamed", re.I)
    # Candidate columns: hold plain strings (not lists/dicts/numbers) and aren't ids/urls.
    strs = [c for c in df.columns if c not in (t, l) and not idlike.search(str(c))
            and df[c].dtype == object and df[c].map(lambda v: isinstance(v, str)).mean() > 0.9]
    longest = lambda cols: max(cols, key=lambda c: df[c].str.len().mean()) if cols else None
    if t is None and l is not None:              # label known by name: text = longest string column
        t = longest(strs)
    elif t is not None and l is None:            # text known: a label must be the only other string column
        l = strs[0] if len(strs) == 1 else None
    elif len(strs) == 2:                         # nothing named: only a plain two-column file qualifies
        t = longest(strs)
        l = next(c for c in strs if c != t)
    if t is None or l is None:
        return None, None
    # A real label column repeats (few distinct values) and is shorter than the text.
    if df[l].nunique() > max(2, 0.2 * len(df)) \
            or df[l].astype(str).str.len().mean() >= df[t].astype(str).str.len().mean():
        return None, None
    return t, l


def load_dataset(data_path, text_col=None, label_col=None, max_rows=300_000):
    """Load every data file under `data_path` (a file, a folder, or a list of
    them) into one (text, label) table. Each file gives at most `max_rows` rows (0 = no cap)."""
    import pandas as pd
    paths = []
    for dp in ([data_path] if isinstance(data_path, str) else data_path):
        if os.path.isdir(dp):
            for root, _, files in os.walk(dp):
                paths += [os.path.join(root, f) for f in sorted(files) if f.lower().endswith(_DATA_EXT)]
        elif os.path.exists(dp):
            paths.append(dp)
        else:
            raise SystemExit(f"Not found: {dp}")
    if not paths:
        raise SystemExit(f"No data files ({', '.join(_DATA_EXT)}) found in {data_path}")

    frames, responses = [], {}
    for p in paths:
        # Peek at the first 1,000 rows to find the columns; only read more if usable.
        try:
            df, resp = _read_any(p, 1000)
        except Exception as e:
            print(f"  skip {os.path.basename(p)}: {e}")
            continue
        for k, v in resp.items():
            responses.setdefault(k, []).extend(v)
        if df is None or df.empty:
            continue
        t, l = _detect_cols(df, text_col, label_col)
        if t is None:
            print(f"  skip {os.path.basename(p)}: no intent/label column found "
                  f"({list(map(str, df.columns))[:8]}); set --text-col / --label-col if it has one")
            continue
        if len(df) >= 1000 and max_rows != 1000:          # more rows than the peek: read them
            df, _ = _read_any(p, max_rows or None)
            if max_rows and len(df) >= max_rows:
                print(f"  note: {os.path.basename(p)} capped at its first {max_rows:,} rows "
                      f"(file is {os.path.getsize(p) / 1e9:.1f} GB; change with --max-rows)")
        r = _pick_col(df, _RESP_COLS, None, avoid=(t, l))
        part = pd.DataFrame({"text": df[t].astype(str), "label": df[l].astype(str)})
        if r is not None:
            for lab, resp in zip(part["label"], df[r]):
                if isinstance(resp, str) and resp.strip():
                    responses.setdefault(lab, []).append(resp.strip())
        print(f"  {os.path.basename(p)}: {len(part):,} rows  (text='{t}', label='{l}'"
              f"{f', response={r!r}' if r is not None else ''})")
        frames.append(part)
    if not frames:
        raise SystemExit("No usable rows found.")
    df = pd.concat(frames, ignore_index=True)
    df["text"] = df["text"].str.strip()
    df = df[(df["text"] != "") & (df["text"].str.lower() != "nan") & (df["label"] != "nan")]
    df = df.drop_duplicates(subset=["text", "label"])
    responses = {k: list(dict.fromkeys(v))[:50] for k, v in responses.items()}
    return df, responses


def train(args):
    try:
        import numpy as np
        import pandas as pd
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression
        from sklearn.model_selection import train_test_split
        from sklearn.metrics import classification_report, accuracy_score
        from sklearn.pipeline import FeatureUnion, Pipeline
    except ImportError:
        raise SystemExit("Training needs pandas + scikit-learn:  pip install pandas scikit-learn")

    print(f"\nLoading data from {', '.join(args.data)}")
    df, responses = load_dataset(args.data, args.text_col, args.label_col, args.max_rows)
    if not args.keep_labels:
        df["label"] = df["label"].map(_canon)
        responses = {_canon(k): v for k, v in responses.items()}
    if not args.no_builtin:
        seed = pd.DataFrame([{"text": t, "label": k} for k, ts in SEED_EXAMPLES.items() for t in ts])
        df = pd.concat([df, seed], ignore_index=True).drop_duplicates(subset=["text", "label"])
    counts = df["label"].value_counts()
    rare = counts[counts < args.min_per_label].index
    if len(rare):
        print(f"  dropping {len(rare)} labels with < {args.min_per_label} examples")
        df = df[~df["label"].isin(rare)]
    if df["label"].nunique() < 2:
        raise SystemExit("Need at least 2 different labels to train.")
    print(f"\nTraining on {len(df):,} examples, {df['label'].nunique()} labels")

    def make():
        return Pipeline([
            ("feats", FeatureUnion([
                ("word", TfidfVectorizer(analyzer="word", ngram_range=(1, 2), sublinear_tf=True,
                                         min_df=1, max_features=args.max_features)),
                ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True,
                                         min_df=2 if len(df) > 2000 else 1,
                                         max_features=args.max_features)),
            ])),
            ("clf", LogisticRegression(C=args.C, max_iter=3000, class_weight="balanced")),
        ])

    X, y = df["text"].tolist(), df["label"].tolist()
    if args.test_size > 0:
        # Stratify only when every label can appear in both splits; otherwise
        # sklearn raises "test_size should be >= number of classes".
        n_test = math.ceil(len(y) * args.test_size)
        n_labels = df["label"].nunique()
        ok = df["label"].value_counts().min() >= 2 and n_test >= n_labels \
            and len(y) - n_test >= n_labels
        Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=args.test_size,
                                              random_state=42, stratify=y if ok else None)
        if not ok:
            print("  (too few examples per label to stratify — using a random split)")
        pipe = make().fit(Xtr, ytr)
        pred = pipe.predict(Xte)
        print(f"\nHeld-out accuracy: {accuracy_score(yte, pred):.3f}  ({len(yte):,} examples)")
        if df["label"].nunique() <= 60:
            print(classification_report(yte, pred, zero_division=0))
    print("Fitting final model on all data...")
    pipe = make().fit(X, y)

    # Export to portable JSON (see OfflineBrain for the matching inference code).
    feats = []
    for name, vec in pipe.named_steps["feats"].transformer_list:
        feats.append({"analyzer": vec.analyzer, "ngram": list(vec.ngram_range),
                      "sublinear": bool(vec.sublinear_tf),
                      "vocab": {k: int(v) for k, v in vec.vocabulary_.items()},
                      "idf": [round(float(v), 6) for v in vec.idf_]})
    clf = pipe.named_steps["clf"]
    coef = []
    for row in clf.coef_:
        nz = np.nonzero(np.abs(row) > 1e-4)[0]
        coef.append({str(int(j)): round(float(row[j]), 5) for j in nz})
    out = args.out or os.path.join("/kaggle/working" if os.path.isdir("/kaggle/working") else HERE,
                                   "adu_model.json")
    model = {
        "labels": [str(c) for c in clf.classes_], "features": feats, "coef": coef,
        "intercept": [round(float(b), 6) for b in clf.intercept_],
        "responses": {k: v for k, v in responses.items() if k in set(map(str, clf.classes_))},
        "meta": {"trained": datetime.datetime.now().isoformat(timespec="seconds"),
                 "examples": len(df), "source": ", ".join(args.data)},
    }
    with open(out, "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False, separators=(",", ":"))

    # Sanity check: the JSON model must agree with sklearn.
    brain = OfflineBrain(out)
    sample = random.Random(0).sample(X, min(200, len(X)))
    agree = sum(brain.predict(s)[0] == p for s, p in zip(sample, pipe.predict(sample)))
    print(f"Saved {out}  ({os.path.getsize(out) / 1e6:.1f} MB) — "
          f"JSON model matches sklearn on {agree}/{len(sample)} samples")
    skills = sorted(set(map(_canon, clf.classes_)) & set(SKILL_INTENTS))
    print(f"Labels that trigger actions: {', '.join(skills) or 'none'}")
    print("Next: download adu_model.json and put it next to adu.py.\n")


def list_datasets(root):
    """Print every dataset under `root`: its files, and for text data the
    rows, columns and which text/label columns ADU would train on."""
    if not os.path.isdir(root):
        raise SystemExit(f"No folder at {root}")
    import collections
    print(f"\nDatasets in {root}\n" + "=" * 60)
    # A dataset = the first folder level that holds files (Kaggle nests some as owner/slug).
    groups = collections.OrderedDict()
    for d, subdirs, files in sorted(os.walk(root)):
        subdirs.sort()
        if not files:
            continue
        rel = os.path.relpath(d, root).split(os.sep)
        key = rel[0] if rel[0] != "." else "(top level)"
        if key == "datasets" and len(rel) >= 3:          # /kaggle/input/datasets/<owner>/<slug>
            key = "/".join(rel[1:3])
        groups.setdefault(key, []).extend(os.path.join(d, f) for f in sorted(files))

    usable = []
    for name, paths in groups.items():
        size = sum(os.path.getsize(p) for p in paths) / 1e6
        exts = collections.Counter(os.path.splitext(p)[1].lower() or "(none)" for p in paths)
        print(f"\n■ {name}   — {len(paths):,} files, {size:,.1f} MB   "
              + ", ".join(f"{n}×{e}" for e, n in exts.most_common(6)))
        data_files = [p for p in paths if p.lower().endswith(_DATA_EXT)]
        if not data_files:
            print("   no text-data files (images/audio/other) — ADU can't train on this")
            continue
        for p in data_files[:8]:
            label = os.path.relpath(p, root)
            try:
                df, resp = _read_any(p, max_rows=1000)
                sampled = len(df) >= 1000
                cols = [str(c) for c in df.columns]
                t, lab = _detect_cols(df)
                if t is not None:
                    verdict = f"ADU will use text='{t}', label='{lab}' ({df[lab].nunique():,} labels)"
                elif _pick_col(df, _TEXT_COLS, None) is not None:
                    verdict = "text only, no intent/label column — not usable for ADU's training"
                else:
                    verdict = "no command text + label columns — not an intent dataset"
                if t is not None and lab is not None:
                    usable.append(os.path.dirname(p))
                rows = (f"first 1,000 rows sampled of {os.path.getsize(p) / 1e6:,.0f} MB"
                        if sampled else f"{len(df):,} rows")
                print(f"   {label}: {rows}; columns {cols[:8]}{' …' if len(cols) > 8 else ''}")
                print(f"      → {verdict}" + (f"; {len(resp)} tags with responses" if resp else ""))
                if t is not None:
                    print(f"      e.g. {str(df[t].iloc[0])[:70]!r}"
                          + (f" → {str(df[lab].iloc[0])[:30]!r}" if lab is not None else ""))
            except Exception as e:
                print(f"   {label}: couldn't read ({str(e)[:80]})")
        if len(data_files) > 8:
            print(f"   … and {len(data_files) - 8} more data files")
    print("\n" + "=" * 60)
    if usable:
        print("Train on one dataset:   main(['train', '--data', '<folder above>'])   in a notebook")
        print("                        python adu.py train --data <folder>          in a terminal")
    else:
        print("No dataset here has recognisable text + label columns.")


def predict_cli(args):
    m = offline_brain()
    if not m:
        raise SystemExit(f"No model at {config.MODEL_PATH}. Train one first.")
    for text in args.text:
        label, conf = m.predict(text)
        canon = _canon(label)
        action = f"-> {canon}({_extract(canon, text)!r})" if canon in SKILL_INTENTS else ""
        print(f"{conf:5.2f}  {label:<20} {action}  | {text}")


# ═════════════════════════════════════════════════════════════════════════════
# 8. VOICE — microphone in, speaker out
# ═════════════════════════════════════════════════════════════════════════════
class Voice:
    def __init__(self):
        import pyttsx3
        import speech_recognition as sr
        self.sr = sr
        self.recognizer = sr.Recognizer()
        self.tts = pyttsx3.init()
        self.tts.setProperty("rate", 175)

    def speak(self, text):
        if not text:
            return
        print(f"🤖 {config.ASSISTANT_NAME}: {text}")
        self.tts.say(text)
        self.tts.runAndWait()

    def listen(self):
        """Returns lowercased text, or '' if nothing understood."""
        sr = self.sr
        with sr.Microphone() as source:
            self.recognizer.adjust_for_ambient_noise(source, duration=0.4)
            print("🎙️  Listening...")
            try:
                audio = self.recognizer.listen(source, timeout=6, phrase_time_limit=8)
            except sr.WaitTimeoutError:
                return ""
        try:
            text = self.recognizer.recognize_google(audio, language=config.LANGUAGE)
            print(f"🗣️  You: {text}")
            return text.lower()
        except sr.UnknownValueError:
            return ""
        except sr.RequestError:
            print("⚠️  Google speech service unreachable (needs internet).")
            return ""


# ═════════════════════════════════════════════════════════════════════════════
# 9. TERMINAL MODES
# ═════════════════════════════════════════════════════════════════════════════
EXIT_WORDS = {"exit", "quit", "stop", "goodbye", "bye", "shut down"}


def _startup_notice():
    brains = (["offline model"] if offline_brain() else []) + \
             ([f"{config.LLM_PROVIDER} LLM"] if llm_ready() else []) + ["keywords"]
    print(f"[ADU] Brains: {' -> '.join(brains)}")


def run_text_mode():
    _startup_notice()
    print(f"{config.ASSISTANT_NAME} (text mode). Type 'exit' to quit.\n")
    while True:
        try:
            command = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not command:
            continue
        if command.lower() in EXIT_WORDS:
            print(f"{config.ASSISTANT_NAME}: Goodbye!")
            break
        print(f"{config.ASSISTANT_NAME}: {handle(command)}\n")


def run_voice_mode():
    _startup_notice()
    v = Voice()
    v.speak(f"{config.ASSISTANT_NAME} online. How can I help?")
    while True:
        command = v.listen()
        if not command:
            continue
        if config.WAKE_WORD:
            if config.WAKE_WORD not in command:
                continue
            command = command.replace(config.WAKE_WORD, "").strip()
        if command in EXIT_WORDS:
            v.speak("Goodbye!")
            break
        v.speak(handle(command))


# ═════════════════════════════════════════════════════════════════════════════
# 10. WEB UI — served to your browser and phone
# ═════════════════════════════════════════════════════════════════════════════
HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>ADU</title>
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
:root{
  --bg:#0b0c10;--side:#08090c;--panel:#12141a;--panel-2:#181b23;--line:#20242e;
  --text:#e7eaf0;--muted:#8a93a6;--faint:#5b6372;
  --accent:#5b8def;--accent-2:#7c6cf2;--ok:#3fcf8e;--warn:#f5a524;--danger:#f0616d;
  --user:#1d2a44;--user-line:#2a3c61;
  --radius:14px;--side-w:272px;
  font-synthesis:none;
}
html,body{height:100%}
body{background:var(--bg);color:var(--text);
  font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
  display:flex;overflow:hidden}
button{font:inherit;color:inherit;background:none;border:0;cursor:pointer}
.ico{width:18px;height:18px;stroke:currentColor;fill:none;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}

/* ── Sidebar ─────────────────────────────────────────── */
.side{width:var(--side-w);flex:none;background:var(--side);border-right:1px solid var(--line);
  display:flex;flex-direction:column;height:100%;transition:transform .25s ease}
.side-top{display:flex;align-items:center;gap:10px;padding:16px 14px 10px}
.brand{display:flex;align-items:center;gap:10px;font-weight:650;letter-spacing:.06em;flex:1}
.logo{width:28px;height:28px;border-radius:8px;display:grid;place-items:center;font-size:12px;font-weight:700;
  background:linear-gradient(135deg,var(--accent),var(--accent-2));color:#fff;letter-spacing:0}
.new-btn{margin:4px 12px 10px;display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:10px;
  border:1px solid var(--line);background:var(--panel);transition:background .15s,border-color .15s}
.new-btn:hover{background:var(--panel-2);border-color:#2c3240}
.search{margin:0 12px 8px;position:relative}
.search input{width:100%;background:transparent;border:1px solid var(--line);border-radius:10px;
  padding:8px 10px 8px 32px;color:var(--text);font:inherit;font-size:13.5px;outline:none}
.search input:focus{border-color:var(--accent)}
.search .ico{position:absolute;left:10px;top:50%;transform:translateY(-50%);width:15px;height:15px;color:var(--faint)}
.chats{flex:1;overflow-y:auto;padding:4px 8px 12px}
.group{font-size:11.5px;font-weight:600;color:var(--faint);text-transform:uppercase;letter-spacing:.07em;
  padding:14px 8px 6px}
.chat-item{display:flex;align-items:center;gap:8px;padding:8px 10px;border-radius:9px;color:#c9cfdb;
  font-size:14px;cursor:pointer;position:relative}
.chat-item:hover{background:var(--panel)}
.chat-item.active{background:var(--panel-2);color:var(--text)}
.chat-item .t{flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.chat-item .del{opacity:0;color:var(--faint);padding:2px;border-radius:6px;display:grid;place-items:center}
.chat-item:hover .del,.chat-item.active .del{opacity:1}
.chat-item .del:hover{color:var(--danger);background:#2a1418}
.empty-side{color:var(--faint);font-size:13px;padding:16px 10px}
.side-foot{border-top:1px solid var(--line);padding:12px 14px;font-size:12.5px;color:var(--muted);
  display:flex;align-items:center;gap:8px}
.dot{width:8px;height:8px;border-radius:50%;background:var(--faint);flex:none}
.dot.ok{background:var(--ok);box-shadow:0 0 8px rgba(63,207,142,.6)}
.dot.warn{background:var(--warn)}
.dot.err{background:var(--danger)}

/* ── Main ────────────────────────────────────────────── */
.main{flex:1;display:flex;flex-direction:column;min-width:0;height:100%}
.top{display:flex;align-items:center;gap:10px;padding:12px 18px;border-bottom:1px solid var(--line);min-height:56px}
.top h1{font-size:15px;font-weight:600;flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.icon-btn{width:36px;height:36px;border-radius:10px;display:grid;place-items:center;color:var(--muted);
  transition:background .15s,color .15s}
.icon-btn:hover{background:var(--panel);color:var(--text)}
.icon-btn.on{color:var(--accent);background:rgba(91,141,239,.12)}
.menu-btn{display:none}

.scroll{flex:1;overflow-y:auto;scroll-behavior:smooth}
.thread{max-width:820px;margin:0 auto;padding:28px 20px 12px;display:flex;flex-direction:column;gap:18px}
.msg{display:flex;gap:12px;align-items:flex-start;animation:rise .25s ease}
@keyframes rise{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.msg .av{width:30px;height:30px;border-radius:9px;flex:none;display:grid;place-items:center;font-size:11px;font-weight:700}
.msg.bot .av{background:linear-gradient(135deg,var(--accent),var(--accent-2));color:#fff}
.msg .body{min-width:0;max-width:100%}
.msg .who{font-size:12.5px;color:var(--muted);margin-bottom:3px;display:flex;gap:8px}
.msg .who time{color:var(--faint)}
.msg .txt{white-space:pre-wrap;word-wrap:break-word;overflow-wrap:anywhere}
.msg .txt a{color:var(--accent)}
.msg.user{flex-direction:row-reverse}
.msg.user .av{display:none}
.msg.user .body{background:var(--user);border:1px solid var(--user-line);padding:10px 14px;
  border-radius:var(--radius) var(--radius) 4px var(--radius);max-width:78%}
.msg.user .who{display:none}
.msg .tools{display:flex;gap:4px;margin-top:6px;opacity:0;transition:opacity .15s}
.msg:hover .tools{opacity:1}
.msg .tools button{font-size:12px;color:var(--faint);padding:3px 8px;border-radius:7px;display:flex;align-items:center;gap:5px}
.msg .tools button:hover{color:var(--text);background:var(--panel)}
.msg .tools .ico{width:13px;height:13px}
.typing{display:flex;gap:4px;padding:8px 0}
.typing i{width:7px;height:7px;border-radius:50%;background:var(--muted);animation:blink 1.2s infinite}
.typing i:nth-child(2){animation-delay:.15s}.typing i:nth-child(3){animation-delay:.3s}
@keyframes blink{0%,80%,100%{opacity:.25;transform:translateY(0)}40%{opacity:1;transform:translateY(-3px)}}

.welcome{max-width:720px;margin:0 auto;padding:12vh 20px 20px;text-align:center}
.welcome .logo{width:48px;height:48px;border-radius:14px;font-size:17px;margin:0 auto 18px}
.welcome h2{font-size:24px;font-weight:650;margin-bottom:6px}
.welcome p{color:var(--muted);margin-bottom:26px}
.sugs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;text-align:left}
.sug{border:1px solid var(--line);background:var(--panel);border-radius:12px;padding:12px 14px;
  transition:border-color .15s,background .15s;text-align:left}
.sug:hover{border-color:#2f3748;background:var(--panel-2)}
.sug b{display:block;font-size:14px;font-weight:600}
.sug span{font-size:13px;color:var(--muted)}

/* ── Composer ────────────────────────────────────────── */
.composer{padding:10px 20px calc(16px + env(safe-area-inset-bottom))}
.box{max-width:820px;margin:0 auto;display:flex;align-items:flex-end;gap:6px;background:var(--panel);
  border:1px solid var(--line);border-radius:18px;padding:8px 8px 8px 16px;transition:border-color .15s}
.box:focus-within{border-color:#34405a}
.box textarea{flex:1;background:none;border:0;outline:none;resize:none;color:var(--text);font:inherit;
  max-height:180px;padding:7px 0;line-height:1.5}
.box textarea::placeholder{color:var(--faint)}
.mic.rec{color:#fff;background:var(--danger);animation:pulse 1.2s infinite}
@keyframes pulse{0%{box-shadow:0 0 0 0 rgba(240,97,109,.5)}70%{box-shadow:0 0 0 10px rgba(240,97,109,0)}100%{box-shadow:0 0 0 0 rgba(240,97,109,0)}}
.send{background:var(--text);color:var(--bg)}
.send:hover{background:#fff;color:var(--bg)}
.send:disabled{background:var(--panel-2);color:var(--faint);cursor:default}
.hint{max-width:820px;margin:8px auto 0;text-align:center;font-size:12px;color:var(--faint)}

.scrim{display:none}
@media (max-width:820px){
  .side{position:fixed;left:0;top:0;bottom:0;z-index:20;transform:translateX(-100%)}
  body.side-open .side{transform:none}
  body.side-open .scrim{display:block;position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:10}
  .menu-btn{display:grid}
  .top{padding:10px 12px}
  .thread{padding:20px 14px 8px}
  .composer{padding:8px 12px calc(12px + env(safe-area-inset-bottom))}
  .msg.user .body{max-width:88%}
  .sugs{grid-template-columns:1fr}
  .welcome{padding-top:8vh}
}
::-webkit-scrollbar{width:10px}::-webkit-scrollbar-thumb{background:#1f232c;border-radius:10px;border:3px solid transparent;background-clip:content-box}
</style>
</head>
<body>
<svg width="0" height="0" style="position:absolute">
  <symbol id="i-plus" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></symbol>
  <symbol id="i-trash" viewBox="0 0 24 24"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/></symbol>
  <symbol id="i-search" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></symbol>
  <symbol id="i-menu" viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h16"/></symbol>
  <symbol id="i-mic" viewBox="0 0 24 24"><rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></symbol>
  <symbol id="i-send" viewBox="0 0 24 24"><path d="M12 19V5M5 12l7-7 7 7"/></symbol>
  <symbol id="i-vol" viewBox="0 0 24 24"><path d="M11 5 6 9H3v6h3l5 4V5zM15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/></symbol>
  <symbol id="i-mute" viewBox="0 0 24 24"><path d="M11 5 6 9H3v6h3l5 4V5zM22 9l-6 6M16 9l6 6"/></symbol>
  <symbol id="i-copy" viewBox="0 0 24 24"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></symbol>
  <symbol id="i-play" viewBox="0 0 24 24"><path d="M11 5 6 9H3v6h3l5 4V5zM15.5 8.5a5 5 0 0 1 0 7"/></symbol>
</svg>

<aside class="side" id="side">
  <div class="side-top">
    <div class="brand"><div class="logo">AD</div>ADU</div>
  </div>
  <button class="new-btn" id="newBtn"><svg class="ico"><use href="#i-plus"/></svg>New chat</button>
  <label class="search"><svg class="ico"><use href="#i-search"/></svg>
    <input id="q" type="search" placeholder="Search chats" autocomplete="off"></label>
  <nav class="chats" id="chats"></nav>
  <div class="side-foot"><span class="dot" id="dot"></span><span id="status">Connecting…</span></div>
</aside>
<div class="scrim" id="scrim"></div>

<main class="main">
  <header class="top">
    <button class="icon-btn menu-btn" id="menuBtn" aria-label="Chats"><svg class="ico"><use href="#i-menu"/></svg></button>
    <h1 id="title">New chat</h1>
    <button class="icon-btn" id="spkBtn" title="Read replies aloud" aria-label="Read replies aloud"><svg class="ico"><use href="#i-mute"/></svg></button>
  </header>

  <section class="scroll" id="scroll">
    <div class="welcome" id="welcome">
      <div class="logo">AD</div>
      <h2>How can I help?</h2>
      <p>Ask anything, or tell me to open apps, check the weather, or search the web.</p>
      <div class="sugs">
        <button class="sug"><b>Open Safari</b><span>Launch an app on this computer</span></button>
        <button class="sug"><b>Weather in Delhi</b><span>Current conditions anywhere</span></button>
        <button class="sug"><b>Top news today</b><span>Latest headlines</span></button>
        <button class="sug"><b>What is machine learning?</b><span>Quick explanations</span></button>
      </div>
    </div>
    <div class="thread" id="thread"></div>
  </section>

  <footer class="composer">
    <div class="box">
      <textarea id="inp" rows="1" placeholder="Message ADU…" autocomplete="off"></textarea>
      <button class="icon-btn mic" id="micBtn" title="Speak" aria-label="Speak"><svg class="ico"><use href="#i-mic"/></svg></button>
      <button class="icon-btn send" id="sendBtn" aria-label="Send" disabled><svg class="ico"><use href="#i-send"/></svg></button>
    </div>
    <div class="hint">ADU runs on your computer and can open and close apps on it.</div>
  </footer>
</main>

<script>
const $ = id => document.getElementById(id);
const thread=$('thread'), scroller=$('scroll'), welcome=$('welcome'), inp=$('inp'),
      sendBtn=$('sendBtn'), micBtn=$('micBtn'), spkBtn=$('spkBtn'), chatsEl=$('chats');
let chats=[], current=null, busy=false, filter='';
let speakerOn = (()=>{try{return localStorage.getItem('adu.spk')==='1'}catch(e){return false}})();

// ── helpers ───────────────────────────────────────────
const esc = s => s.replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const linkify = s => esc(s).replace(/(https?:\/\/[^\s<]+)/g,'<a href="$1" target="_blank" rel="noopener">$1</a>');
const fmtTime = ts => new Date(ts*1000).toLocaleTimeString([], {hour:'numeric', minute:'2-digit'});
const icon = (id, cls='ico') => `<svg class="${cls}"><use href="#${id}"/></svg>`;
async function api(path, opts={}){
  const r = await fetch(path, {headers:{'Content-Type':'application/json'}, ...opts});
  if(!r.ok) throw new Error(r.status);
  return r.json();
}
function scrollDown(){ scroller.scrollTop = scroller.scrollHeight; }
function setBusy(b){ busy=b; sendBtn.disabled = b || !inp.value.trim(); micBtn.disabled=b; }

// ── sidebar ───────────────────────────────────────────
function groupOf(ts){
  const d=new Date(ts*1000), now=new Date(), day=864e5;
  const start=new Date(now.getFullYear(),now.getMonth(),now.getDate()).getTime();
  if(d>=start) return 'Today';
  if(d>=start-day) return 'Yesterday';
  if(d>=start-6*day) return 'Previous 7 days';
  if(d>=start-29*day) return 'Previous 30 days';
  return d.toLocaleDateString([], {month:'long', year:'numeric'});
}
function renderChats(){
  const list = chats.filter(c => !filter || c.title.toLowerCase().includes(filter));
  if(!list.length){
    chatsEl.innerHTML = `<div class="empty-side">${filter ? 'No chats match.' : 'Your chats will appear here.'}</div>`;
    return;
  }
  let html='', last='';
  for(const c of list){
    const g=groupOf(c.updated);
    if(g!==last){ html+=`<div class="group">${g}</div>`; last=g; }
    html+=`<div class="chat-item${current&&current.id===c.id?' active':''}" data-id="${c.id}" title="${esc(c.title)}">
      <span class="t">${esc(c.title)}</span>
      <button class="del" data-del="${c.id}" aria-label="Delete chat">${icon('i-trash')}</button></div>`;
  }
  chatsEl.innerHTML = html;
}
async function loadChats(){
  try{ chats = await api('/api/chats'); }catch(e){ chats=[]; }
  renderChats();
}
chatsEl.addEventListener('click', async e => {
  const del = e.target.closest('[data-del]');
  if(del){
    e.stopPropagation();
    const id=del.dataset.del, c=chats.find(x=>x.id===id);
    if(!confirm(`Delete "${c?c.title:'this chat'}"?`)) return;
    await api('/api/chats/'+id, {method:'DELETE'}).catch(()=>{});
    if(current&&current.id===id) newChat();
    loadChats(); return;
  }
  const item = e.target.closest('.chat-item');
  if(item) openChat(item.dataset.id);
});
$('q').addEventListener('input', e => { filter=e.target.value.trim().toLowerCase(); renderChats(); });

// ── thread ────────────────────────────────────────────
function msgHTML(m){
  const bot = m.role!=='user';
  return `<div class="msg ${bot?'bot':'user'}">
    <div class="av">AD</div>
    <div class="body">
      <div class="who">ADU <time>${m.ts?fmtTime(m.ts):''}</time></div>
      <div class="txt">${linkify(m.text)}</div>
      ${bot?`<div class="tools"><button data-copy>${icon('i-copy')}Copy</button><button data-say>${icon('i-play')}Read aloud</button></div>`:''}
    </div></div>`;
}
function renderThread(){
  const msgs = current ? current.messages : [];
  welcome.style.display = msgs.length ? 'none' : '';
  thread.innerHTML = msgs.map(msgHTML).join('');
  $('title').textContent = current ? current.title : 'New chat';
  document.title = current ? `${current.title} · ADU` : 'ADU';
  scrollDown();
}
thread.addEventListener('click', e => {
  const b = e.target.closest('button'); if(!b) return;
  const txt = b.closest('.body').querySelector('.txt').innerText;
  if(b.hasAttribute('data-copy')){
    navigator.clipboard?.writeText(txt);
    const old=b.innerHTML; b.textContent='Copied'; setTimeout(()=>b.innerHTML=old,1200);
  }
  if(b.hasAttribute('data-say')) say(txt, true);
});
async function openChat(id){
  closeSide();
  try{ current = await api('/api/chats/'+id); }catch(e){ if(location.hash) history.replaceState(null,'',location.pathname); return; }
  if(location.hash !== '#c='+id) history.pushState(null,'','#c='+id);
  renderThread(); renderChats(); inp.focus();
}
function newChat(){
  current=null; if(location.hash) history.pushState(null,'',location.pathname);
  renderThread(); renderChats(); closeSide(); inp.focus();
}
window.addEventListener('popstate', () => {
  const m = location.hash.match(/^#c=(\w+)/);
  if(m) openChat(m[1]); else { current=null; renderThread(); renderChats(); }
});
$('newBtn').addEventListener('click', newChat);

// ── sending ───────────────────────────────────────────
async function send(text){
  text = (text ?? inp.value).trim();
  if(!text || busy) return;
  inp.value=''; autosize(); setBusy(true);
  if(!current) current = {id:null, title:text.slice(0,60), messages:[]};
  current.messages.push({role:'user', text, ts:Date.now()/1000});
  renderThread();
  const typing = document.createElement('div');
  typing.className='msg bot';
  typing.innerHTML='<div class="av">AD</div><div class="body"><div class="who">ADU</div><div class="typing"><i></i><i></i><i></i></div></div>';
  thread.appendChild(typing); scrollDown();
  let reply;
  try{
    const d = await api('/chat', {method:'POST', body:JSON.stringify({command:text, chat_id:current.id})});
    reply = d.reply || 'Done.';
    if(d.chat_id && current.id !== d.chat_id){ current.id = d.chat_id; history.pushState(null,'','#c='+d.chat_id); }
    if(d.title) current.title = d.title;
  }catch(e){
    reply = 'Can’t reach ADU on your computer. Make sure it’s running (python adu.py), then try again.';
  }
  current.messages.push({role:'assistant', text:reply, ts:Date.now()/1000});
  renderThread(); setBusy(false); inp.focus();
  say(reply);
  loadChats();
}
sendBtn.addEventListener('click', ()=>send());
inp.addEventListener('keydown', e => {
  if(e.key==='Enter' && !e.shiftKey && !e.isComposing){ e.preventDefault(); send(); }
});
function autosize(){ inp.style.height='auto'; inp.style.height=Math.min(inp.scrollHeight,180)+'px'; sendBtn.disabled = busy || !inp.value.trim(); }
inp.addEventListener('input', autosize);
document.querySelectorAll('.sug').forEach(b => b.addEventListener('click', () => send(b.querySelector('b').textContent)));

// ── speaker ───────────────────────────────────────────
function paintSpk(){
  spkBtn.classList.toggle('on', speakerOn);
  spkBtn.innerHTML = icon(speakerOn?'i-vol':'i-mute');
  spkBtn.title = speakerOn ? 'Reading replies aloud (click to mute)' : 'Read replies aloud';
}
spkBtn.addEventListener('click', () => {
  speakerOn=!speakerOn; paintSpk();
  try{ localStorage.setItem('adu.spk', speakerOn?'1':'0'); }catch(e){}
  if(!speakerOn) window.speechSynthesis?.cancel();
});
function say(text, force){
  if((!speakerOn && !force) || !window.speechSynthesis) return;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text); u.rate=1.03;
  speechSynthesis.speak(u);
}
paintSpk();

// ── mic (Web Speech API — best in Chrome) ─────────────
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
let rec=null;
if(!SpeechRec){ micBtn.title='Voice input needs Chrome'; micBtn.style.opacity=.4; }
micBtn.addEventListener('click', () => {
  if(!SpeechRec){ alert('Voice input works in Chrome. Open this page in Chrome to talk to ADU.'); return; }
  if(rec){ rec.stop(); return; }
  rec = new SpeechRec(); rec.lang='en-IN'; rec.interimResults=true; rec.continuous=false;
  micBtn.classList.add('rec'); inp.placeholder='Listening…';
  let finalText='';
  rec.onresult = e => {
    let t=''; for(const r of e.results){ t+=r[0].transcript; if(r.isFinal) finalText=t; }
    inp.value=t; autosize();
  };
  rec.onend = () => {
    micBtn.classList.remove('rec'); inp.placeholder='Message ADU…'; rec=null;
    if((finalText||inp.value).trim()) send(finalText||inp.value);
  };
  rec.onerror = () => { micBtn.classList.remove('rec'); inp.placeholder='Message ADU…'; rec=null; };
  rec.start();
});

// ── mobile sidebar ────────────────────────────────────
function closeSide(){ document.body.classList.remove('side-open'); }
$('menuBtn').addEventListener('click', () => document.body.classList.toggle('side-open'));
$('scrim').addEventListener('click', closeSide);

// ── status ────────────────────────────────────────────
(async () => {
  const dot=$('dot'), st=$('status');
  try{
    const d = await api('/health');
    dot.className = 'dot ' + (d.key_set ? 'ok' : 'warn');
    st.textContent = d.brain || (d.key_set ? 'Online' : 'Basic mode');
  }catch(e){ dot.className='dot err'; st.textContent='ADU not reachable'; }
})();

loadChats(); renderThread(); inp.focus();
{ const m = location.hash.match(/^#c=(\w+)/); if(m) openChat(m[1]); }
</script>
</body>
</html>"""


def _local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def run_server():
    from flask import Flask, request, jsonify
    app = Flask(__name__)

    @app.route("/")
    def index():
        return HTML, 200, {"Content-Type": "text/html; charset=utf-8"}

    store = ChatStore(os.path.join(HERE, "adu_chats.json"))

    @app.route("/health")
    def health():
        return jsonify(ok=True, key_set=bool(llm_ready() or offline_brain()), brain=brain_summary())

    @app.route("/api/chats")
    def list_chats():
        return jsonify(store.list())

    @app.route("/api/chats/<cid>", methods=["GET", "DELETE"])
    def one_chat(cid):
        if request.method == "DELETE":
            store.delete(cid)
            return jsonify(ok=True)
        c = store.get(cid)
        return (jsonify(c), 200) if c else (jsonify(error="not found"), 404)

    @app.route("/chat", methods=["POST"])
    def chat():
        data = request.get_json(silent=True) or {}
        command = (data.get("command") or "").strip()
        if not command:
            return jsonify(reply="")
        prev = store.get(data.get("chat_id") or "")
        history = prev["messages"] if prev else []
        try:
            reply = handle(command, history)
        except Exception as e:
            reply = f"Something went wrong: {e}"
        cid = store.add(prev and prev["id"], "user", command)
        store.add(cid, "assistant", reply)
        return jsonify(reply=reply, chat_id=cid, title=store.get(cid)["title"])

    ip, port = _local_ip(), config.PORT
    _startup_notice()
    print("\n" + "=" * 46)
    print(f"  {config.ASSISTANT_NAME} is running!")
    print(f"  Desktop : http://localhost:{port}")
    print(f"  Mobile  : http://{ip}:{port}")
    print("  (both devices must be on the same WiFi)")
    print("=" * 46 + "\n")
    threading.Timer(1.2, lambda: webbrowser.open(f"http://localhost:{port}")).start()
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)


# ═════════════════════════════════════════════════════════════════════════════
# 11. DESKTOP UI — tkinter window with an animated orb
# ═════════════════════════════════════════════════════════════════════════════
try:
    import tkinter as tk
except ImportError:          # e.g. headless Kaggle images — only `desktop` mode needs it
    tk = None

# ── Palette ──────────────────────────────────────────────────────────────────
BG        = "#07080f"
SURFACE   = "#0b0d18"
INPUT_BG  = "#0f1623"
FIELD_BG  = "#141e30"

TEXT_HI   = "#dde8ff"
TEXT_MID  = "#3b5a8c"
TEXT_HIST = "#1e3558"

C_IDLE    = (74,  144, 232)   # blue
C_THINK   = (167, 139, 250)   # violet
C_SPEAK   = (74,  222, 128)   # emerald
C_LISTEN  = (255, 100,  60)   # warm orange — mic active

FONT_BRAND = ("Segoe UI", 8, "bold")
FONT_STATE = ("Segoe UI", 8)
FONT_RESP  = ("Segoe UI", 14)
FONT_HIST  = ("Segoe UI", 9)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _lerp(a, b, t):
    return a + (b - a) * t

def _lerp_rgb(a, b, t):
    return tuple(int(_lerp(a[i], b[i], t)) for i in range(3))

def _hex(rgb):
    return "#{:02x}{:02x}{:02x}".format(*rgb)

def _blend(hex1, hex2, t):
    a = tuple(int(hex1[i:i+2], 16) for i in (1, 3, 5))
    b = tuple(int(hex2[i:i+2], 16) for i in (1, 3, 5))
    return _hex(_lerp_rgb(a, b, t))


# ── App ───────────────────────────────────────────────────────────────────────

class ADUApp:
    _STATES = {"idle": C_IDLE, "thinking": C_THINK, "speaking": C_SPEAK, "listening": C_LISTEN}

    def __init__(self, root: tk.Tk):
        self.root   = root
        self.root.title(config.ASSISTANT_NAME)
        self.root.geometry("480x660")
        self.root.minsize(400, 560)
        self.root.configure(bg=BG)
        self.root.resizable(True, True)

        self._state   = "idle"
        self._tick    = 0.0
        self._cur_rgb = list(C_IDLE)
        self._tgt_rgb = list(C_IDLE)

        self._heard_alpha  = 0.0
        self._heard_text   = ""
        self._resp_alpha   = 1.0
        self._resp_pending = None
        self._fading_in    = False

        self._voice        = None        # lazy-loaded on first mic use
        self._speaker_on   = False       # ADU speaks responses aloud

        self._build_ui()
        self._animate()
        self._show_response(f"Hello! I'm {config.ASSISTANT_NAME}. How can I help?")

    # ── Layout ────────────────────────────────────────────────────────────────

    def _build_ui(self):
        # Header
        hdr = tk.Frame(self.root, bg=BG)
        hdr.pack(fill=tk.X, padx=26, pady=(20, 0))
        tk.Label(hdr, text="A D U", font=FONT_BRAND, bg=BG,
                 fg=TEXT_MID).pack(side=tk.LEFT)
        self._dot = tk.Label(hdr, text="●", font=("Segoe UI", 10),
                             bg=BG, fg=_hex(C_IDLE))
        self._dot.pack(side=tk.RIGHT, padx=(8, 0))
        # Speaker toggle — right of dot
        self._spk_btn = tk.Button(
            hdr, text="♪", font=("Segoe UI", 11), bg=BG,
            fg=TEXT_MID, relief=tk.FLAT, bd=0, cursor="hand2",
            activebackground=BG, activeforeground=TEXT_HI,
            command=self._toggle_speaker,
        )
        self._spk_btn.pack(side=tk.RIGHT)

        # Stage — canvas + labels centered
        stage = tk.Frame(self.root, bg=BG)
        stage.pack(fill=tk.BOTH, expand=True)

        # Heard echo (above orb)
        self._heard_var = tk.StringVar(value="")
        self._heard_lbl = tk.Label(stage, textvariable=self._heard_var,
                                   bg=BG, fg=TEXT_HIST,
                                   font=("Segoe UI", 11, "italic"))
        self._heard_lbl.pack(pady=(0, 10))

        # Orb canvas
        self._canvas = tk.Canvas(stage, bg=BG, width=180, height=180,
                                  highlightthickness=0, bd=0)
        self._canvas.pack()
        self._orb_items = {}
        self._init_orb()
        self.root.bind("<Configure>", self._on_resize)

        # State label
        self._state_var = tk.StringVar(value="")
        tk.Label(stage, textvariable=self._state_var,
                 bg=BG, fg=TEXT_MID, font=FONT_STATE).pack(pady=(10, 0))

        # Response text — the hero
        resp_frame = tk.Frame(stage, bg=BG)
        resp_frame.pack(fill=tk.X, padx=40, pady=(18, 0))
        self._resp_var = tk.StringVar(value="")
        self._resp_lbl = tk.Label(resp_frame, textvariable=self._resp_var,
                                   bg=BG, fg=TEXT_HI, font=FONT_RESP,
                                   wraplength=380, justify=tk.CENTER,
                                   anchor=tk.CENTER)
        self._resp_lbl.pack(fill=tk.X, ipady=4)

        # Divider
        tk.Frame(self.root, bg="#0c1522", height=1).pack(fill=tk.X, pady=(8, 0))

        # History strip
        hist_frame = tk.Frame(self.root, bg=BG)
        hist_frame.pack(fill=tk.X, padx=26, pady=(6, 4))
        self._hist = tk.Text(hist_frame, bg=BG, fg=TEXT_HIST,
                              font=FONT_HIST, bd=0, relief=tk.FLAT,
                              state=tk.DISABLED, wrap=tk.WORD,
                              height=4, cursor="arrow")
        self._hist.pack(fill=tk.X)
        self._hist.tag_config("you",    foreground="#2a5a8a", font=(FONT_HIST[0], FONT_HIST[1], "bold"))
        self._hist.tag_config("ADU", foreground="#2a4a7a", font=(FONT_HIST[0], FONT_HIST[1], "bold"))
        self._hist.tag_config("body",   foreground=TEXT_HIST)

        # Divider
        tk.Frame(self.root, bg="#0c1522", height=1).pack(fill=tk.X)

        # Input bar
        bar = tk.Frame(self.root, bg=INPUT_BG, pady=12, padx=14)
        bar.pack(fill=tk.X, side=tk.BOTTOM)

        field_frame = tk.Frame(bar, bg=FIELD_BG,
                                highlightbackground="#1e2f4a",
                                highlightthickness=1)
        field_frame.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))

        self._entry = tk.Entry(field_frame, bg=FIELD_BG, fg=TEXT_HI,
                                font=("Segoe UI", 13),
                                insertbackground=TEXT_HI,
                                relief=tk.FLAT, bd=0)
        self._entry.pack(fill=tk.X, ipady=9, padx=12)
        self._entry.bind("<Return>", self._on_send)
        self._entry.focus_set()

        self._btn = tk.Button(bar, text="›", bg=_hex(C_IDLE), fg="white",
                               font=("Segoe UI", 18), relief=tk.FLAT,
                               width=3, pady=5, cursor="hand2",
                               activebackground=_hex(C_IDLE),
                               activeforeground="white",
                               command=self._on_send)
        self._btn.pack(side=tk.RIGHT)

        # Mic button
        self._mic_btn = tk.Button(
            bar, text="🎤", font=("Segoe UI", 13), bg=FIELD_BG,
            fg=TEXT_MID, relief=tk.FLAT, width=3, pady=5,
            cursor="hand2", activebackground=FIELD_BG,
            activeforeground=TEXT_HI, command=self._on_mic,
        )
        self._mic_btn.pack(side=tk.RIGHT, padx=(0, 6))

    # ── Orb ───────────────────────────────────────────────────────────────────

    def _init_orb(self):
        """Draw orb elements; called once then updated each frame."""
        c = self._canvas
        c.delete("all")
        cx, cy, R = 90, 90, 50

        self._orb_cx = cx
        self._orb_cy = cy
        self._orb_R  = R

        col = _hex(C_IDLE)
        bg  = BG

        # 3 glow rings (outer to inner order for layering)
        self._rings = [
            c.create_oval(cx-R-63, cy-R-63, cx+R+63, cy+R+63,
                          outline=bg, width=1.5, fill=""),
            c.create_oval(cx-R-42, cy-R-42, cx+R+42, cy+R+42,
                          outline=bg, width=1.5, fill=""),
            c.create_oval(cx-R-21, cy-R-21, cx+R+21, cy+R+21,
                          outline=bg, width=1.5, fill=""),
        ]

        # Core sphere (solid — gradient approximated with inner highlight)
        self._core = c.create_oval(cx-R, cy-R, cx+R, cy+R,
                                    fill=col, outline="")
        # Highlight spot (top-left quarter)
        hs = R // 3
        self._hilite = c.create_oval(cx-hs-2, cy-hs-8,
                                      cx+hs//2, cy-hs//2+2,
                                      fill=_blend(col, "#ffffff", 0.5),
                                      outline="")

    def _on_resize(self, event):
        if event.widget is not self.root:
            return
        # Recentre orb canvas horizontally; let height stay fixed
        new_cx = max(90, event.width // 2)
        self._orb_cx = new_cx

    # ── Animation loop ────────────────────────────────────────────────────────

    def _animate(self):
        self._tick += (0.013 if self._state == "idle"
                       else 0.038 if self._state == "thinking" else 0.025)
        t = self._tick

        # Lerp current color toward target
        self._cur_rgb = [_lerp(self._cur_rgb[i], self._tgt_rgb[i], 0.05)
                         for i in range(3)]
        rgb = tuple(int(v) for v in self._cur_rgb)
        col = _hex(rgb)

        cx, cy, R = self._orb_cx, self._orb_cy, self._orb_R

        # Animate rings
        for i, ring in enumerate(self._rings):
            phase = t * 1.6 + i * 1.4
            wave  = math.sin(phase) * 0.5 + 0.5
            ext   = (i + 1) * 21 + wave * (i + 1) * 8
            rr    = R + ext
            fade  = wave * (0.4 if self._state == "idle" else 0.9)
            ring_col = _blend(col, BG, 1.0 - fade * 0.28)
            self._canvas.coords(ring,
                                cx - rr, cy - rr, cx + rr, cy + rr)
            self._canvas.itemconfig(ring, outline=ring_col)

        # Breathe core
        breathe = 1.0 + 0.05 * math.sin(t * 2.8)
        cr = R * breathe
        self._canvas.coords(self._core,
                            cx - cr, cy - cr, cx + cr, cy + cr)
        core_col = _blend(col, "#ffffff", 0.06 * breathe)
        self._canvas.itemconfig(self._core, fill=core_col)

        # Update highlight
        hs = cr / 3
        self._canvas.coords(self._hilite,
                            cx - hs - 2, cy - hs - 8,
                            cx + hs / 2, cy - hs / 2 + 2)
        self._canvas.itemconfig(self._hilite,
                                fill=_blend(col, "#ffffff", 0.52))

        # Update dot & button color
        self._dot.config(fg=col)
        self._btn.config(bg=col, activebackground=col)

        # Heard echo fade
        if self._heard_alpha > 0:
            self._heard_alpha = max(0.0, self._heard_alpha - 0.018)
            shade = _blend("#dde8ff", BG, 1.0 - self._heard_alpha * 0.30)
            self._heard_lbl.config(fg=shade)
            if self._heard_alpha <= 0:
                self._heard_var.set("")

        # Response fade-in
        if self._fading_in:
            self._resp_alpha = min(1.0, self._resp_alpha + 0.06)
            shade = _blend(TEXT_HI, BG, 1.0 - self._resp_alpha)
            self._resp_lbl.config(fg=shade)
            if self._resp_alpha >= 1.0:
                self._fading_in = False

        self.root.after(30, self._animate)

    # ── State ─────────────────────────────────────────────────────────────────

    def _set_state(self, s: str):
        self._state   = s
        self._tgt_rgb = list(self._STATES[s])
        labels = {"thinking": "thinking…", "listening": "listening…"}
        self._state_var.set(labels.get(s, ""))
        # Mic button lights up orange when listening, dims otherwise
        if s == "listening":
            self._mic_btn.config(bg=_hex(C_LISTEN), fg="white",
                                  activebackground=_hex(C_LISTEN))
        else:
            self._mic_btn.config(bg=FIELD_BG, fg=TEXT_MID,
                                  activebackground=FIELD_BG)

    # ── Chat helpers ──────────────────────────────────────────────────────────

    def _show_response(self, text: str):
        self._resp_alpha = 0.0
        self._fading_in  = True
        self._resp_var.set(text)
        self._resp_lbl.config(fg=BG)

    def _add_history(self, who: str, text: str):
        short = text[:60] + ("…" if len(text) > 60 else "")
        tag   = "you" if who == "You" else "ADU"
        self._hist.config(state=tk.NORMAL)
        self._hist.insert(tk.END, f"{who}  ", tag)
        self._hist.insert(tk.END, short + "\n", "body")
        # Keep at most 6 lines
        lines = int(self._hist.index("end-1c").split(".")[0])
        if lines > 6:
            self._hist.delete("1.0", "2.0")
        self._hist.config(state=tk.DISABLED)
        self._hist.see(tk.END)

    # ── Speaker toggle ────────────────────────────────────────────────────────

    def _toggle_speaker(self):
        self._speaker_on = not self._speaker_on
        if self._speaker_on:
            self._spk_btn.config(fg=_hex(C_SPEAK))
            if self._voice is None:
                self._voice = Voice()
        else:
            self._spk_btn.config(fg=TEXT_MID)

    # ── Mic handler ───────────────────────────────────────────────────────────

    def _on_mic(self):
        if self._state != "idle":
            return
        if self._voice is None:
            self._voice = Voice()

        self._set_state("listening")
        self._btn.config(state=tk.DISABLED)
        self._mic_btn.config(state=tk.DISABLED)
        self._entry.config(state=tk.DISABLED)

        def worker():
            text = self._voice.listen()
            self.root.after(0, self._after_listen, text)

        threading.Thread(target=worker, daemon=True).start()

    def _after_listen(self, text: str):
        if not text:
            # Nothing heard — go back to idle
            self._set_state("idle")
            self._btn.config(state=tk.NORMAL)
            self._mic_btn.config(state=tk.NORMAL)
            self._entry.config(state=tk.NORMAL)
            self._entry.focus_set()
            return
        self._process_command(text)

    # ── Shared command processor ──────────────────────────────────────────────

    def _process_command(self, command: str):
        if command.lower() in {"exit", "quit", "bye", "goodbye"}:
            self._add_history("You", command)
            self._show_response("Goodbye. Close the window whenever you like.")
            self._set_state("idle")
            self._btn.config(state=tk.NORMAL)
            self._mic_btn.config(state=tk.NORMAL)
            self._entry.config(state=tk.NORMAL)
            return

        self._heard_var.set(f'"{command}"')
        self._heard_alpha = 1.0
        self._heard_lbl.config(fg="#dde8ff")
        self._add_history("You", command)

        self._set_state("thinking")
        self._btn.config(state=tk.DISABLED)
        self._mic_btn.config(state=tk.DISABLED)
        self._entry.config(state=tk.DISABLED)

        def worker():
            reply = handle(command)
            self.root.after(0, self._on_reply, reply)

        threading.Thread(target=worker, daemon=True).start()

    # ── Send handler ──────────────────────────────────────────────────────────

    def _on_send(self, _event=None):
        command = self._entry.get().strip()
        if not command or self._state != "idle":
            return
        self._entry.delete(0, tk.END)
        self._process_command(command)

    def _on_reply(self, reply: str):
        self._set_state("speaking")
        self._show_response(reply)
        self._add_history(config.ASSISTANT_NAME, reply)
        self._btn.config(state=tk.NORMAL)
        self._mic_btn.config(state=tk.NORMAL)
        self._entry.config(state=tk.NORMAL)
        self._entry.focus_set()
        # Speak aloud if speaker is on
        if self._speaker_on and self._voice:
            threading.Thread(target=self._voice.speak,
                             args=(reply,), daemon=True).start()
        self.root.after(2400, lambda: self._set_state("idle"))



def run_desktop():
    if tk is None:
        raise SystemExit("tkinter isn't available in this Python.")
    _startup_notice()
    root = tk.Tk()
    root.lift()
    root.attributes("-topmost", True)
    root.after(200, lambda: root.attributes("-topmost", False))
    ADUApp(root)
    root.mainloop()


# ═════════════════════════════════════════════════════════════════════════════
# 12. ENTRY POINT
# ═════════════════════════════════════════════════════════════════════════════
def main(argv=None):
    p = argparse.ArgumentParser(prog="adu.py", description="ADU home assistant (single file).")
    sub = p.add_subparsers(dest="mode")
    sub.add_parser("web", help="web UI for browser + phone (default)")
    sub.add_parser("desktop", help="desktop window")
    sub.add_parser("voice", help="voice loop in the terminal")
    sub.add_parser("text", help="type commands in the terminal")

    t = sub.add_parser("train", help="train the offline brain on your dataset(s)")
    t.add_argument("--data", required=True, nargs="+",
                   help="one or more dataset files or folders (e.g. /kaggle/input/<name>)")
    t.add_argument("--text-col", help="column holding the command text (auto-detected)")
    t.add_argument("--label-col", help="column holding the intent / label (auto-detected)")
    t.add_argument("--out", help="output path (default: /kaggle/working/adu_model.json on Kaggle)")
    t.add_argument("--test-size", type=float, default=0.15, help="held-out share for accuracy (0 = skip)")
    t.add_argument("--max-features", type=int, default=30000, help="vocabulary cap per feature type")
    t.add_argument("--C", type=float, default=10.0, help="LogisticRegression strength (higher = less regularised)")
    t.add_argument("--min-per-label", type=int, default=2, help="drop labels with fewer examples")
    t.add_argument("--max-rows", type=int, default=300_000,
                   help="read at most this many rows from each file (0 = all); protects against huge files")
    t.add_argument("--no-builtin", action="store_true", help="don't add ADU's built-in skill examples")
    t.add_argument("--keep-labels", action="store_true",
                   help="don't rename dataset labels like 'time'/'search' to ADU's skill names")

    pr = sub.add_parser("predict", help="test the trained model on some text")
    pr.add_argument("text", nargs="+")

    ds = sub.add_parser("datasets", help="list the datasets in a folder and what ADU can train on")
    ds.add_argument("--data", default="/kaggle/input", help="folder to inspect (default: /kaggle/input)")

    # In a notebook, sys.argv holds the kernel's own flags (-f kernel.json) — never parse those.
    if argv is None and IN_NOTEBOOK:
        argv = []
    args, _ = p.parse_known_args(argv)
    mode = args.mode or ("datasets" if IN_NOTEBOOK and ON_KAGGLE else "help" if IN_NOTEBOOK else "web")
    if mode == "help":
        p.print_help()
        print('\nIn a notebook, call e.g.  main(["train", "--data", "/path/to/dataset"])')
    elif mode == "datasets":
        list_datasets(getattr(args, "data", "/kaggle/input"))
    elif mode == "train":
        train(args)
    elif mode == "predict":
        predict_cli(args)
    elif mode == "text":
        run_text_mode()
    elif mode == "voice":
        try:
            run_voice_mode()
        except KeyboardInterrupt:
            print("\nBye!")
    elif mode == "desktop":
        run_desktop()
    else:
        run_server()


if __name__ == "__main__":
    main()
