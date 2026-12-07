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
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
import xml.etree.ElementTree as ET

try:
    HERE = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
except NameError:            # pasted into a Jupyter / Kaggle notebook cell: no __file__
    HERE = os.getcwd()
IN_NOTEBOOK = "ipykernel" in sys.modules
ON_KAGGLE = os.path.isdir("/kaggle/input")

# Where chats, the pairing code, the trained model and .env live. Running from source it's
# this folder; the packaged desktop app (ADU.app / ADU.exe) uses the user's app-data folder,
# because files inside an app bundle are read-only and replaced on every update.
if getattr(sys, "frozen", False):
    DATA_DIR = (os.path.expanduser("~/Library/Application Support/ADU") if sys.platform == "darwin"
                else os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "ADU"))
    os.makedirs(DATA_DIR, exist_ok=True)
else:
    DATA_DIR = HERE

# A windowed app (ADU.exe / ADU.app) has no console: keep its output in DATA_DIR/adu.log.
if getattr(sys, "frozen", False) and (sys.stdout is None or sys.stderr is None):
    try:
        _log = open(os.path.join(DATA_DIR, "adu.log"), "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or _log
        sys.stderr = sys.stderr or _log
    except OSError:
        pass


# ═════════════════════════════════════════════════════════════════════════════
# 1. SETTINGS
# ═════════════════════════════════════════════════════════════════════════════
def _load_dotenv():
    for path in dict.fromkeys([os.path.join(DATA_DIR, ".env"), os.path.join(HERE, ".env")]):
        if not os.path.exists(path):
            continue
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
    MODEL_PATH = os.getenv("ADU_MODEL", os.path.join(DATA_DIR, "adu_model.json"))
    MIN_CONFIDENCE = 0.45          # below this, ask the LLM (if any) instead


# ═════════════════════════════════════════════════════════════════════════════
# 2. SKILLS — the things ADU can actually do. Each returns a sentence to speak.
# ═════════════════════════════════════════════════════════════════════════════
SYSTEM = platform.system()   # 'Windows' | 'Darwin' (mac) | 'Linux'


# Spoken nicknames -> the name the app is installed under (or a URI that opens it).
APP_ALIASES = {
    "Windows": {
        "edge": "Microsoft Edge", "microsoft edge": "Microsoft Edge", "chrome": "Google Chrome",
        "files": "explorer", "file explorer": "explorer", "explorer": "explorer", "my computer": "explorer",
        "this pc": "explorer", "finder": "explorer", "documents": "explorer",
        "settings": "ms-settings:", "store": "ms-windows-store:", "microsoft store": "ms-windows-store:",
        "calculator": "calc", "notepad": "notepad", "paint": "mspaint", "cmd": "cmd",
        "command prompt": "cmd", "terminal": "wt", "task manager": "taskmgr", "control panel": "control",
        "word": "Word", "excel": "Excel", "powerpoint": "PowerPoint", "outlook": "Outlook",
        "camera": "Camera", "photos": "Photos", "mail": "Mail", "clock": "Clock", "maps": "Maps",
        "music": "Apple Music", "itunes": "Apple Music", "teams": "Microsoft Teams", "vs code": "Visual Studio Code",
        "vscode": "Visual Studio Code", "code": "Visual Studio Code",
    },
    "Darwin": {
        "files": "Finder", "file explorer": "Finder", "explorer": "Finder", "edge": "Microsoft Edge",
        "chrome": "Google Chrome", "apple music": "Music", "itunes": "Music", "settings": "System Settings",
        "system preferences": "System Settings", "word": "Microsoft Word", "excel": "Microsoft Excel",
        "powerpoint": "Microsoft PowerPoint", "vs code": "Visual Studio Code", "vscode": "Visual Studio Code",
        "terminal": "Terminal", "calculator": "Calculator", "notes": "Notes", "teams": "Microsoft Teams",
    },
}
# If the app isn't installed, open its website instead.
APP_WEB = {
    "whatsapp": "https://web.whatsapp.com", "apple music": "https://music.apple.com", "music": "https://music.apple.com",
    "spotify": "https://open.spotify.com", "youtube": "https://www.youtube.com", "youtube music": "https://music.youtube.com",
    "gmail": "https://mail.google.com", "instagram": "https://www.instagram.com", "telegram": "https://web.telegram.org",
    "netflix": "https://www.netflix.com", "chatgpt": "https://chatgpt.com", "teams": "https://teams.microsoft.com",
    "outlook": "https://outlook.live.com", "word": "https://www.office.com", "excel": "https://www.office.com",
    "powerpoint": "https://www.office.com", "discord": "https://discord.com/app", "facebook": "https://www.facebook.com",
    "twitter": "https://x.com", "x": "https://x.com", "linkedin": "https://www.linkedin.com", "maps": "https://maps.google.com",
}


def _app_key(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _best_app_match(name, names):
    """Pick the installed app whose name best matches what was said (or None)."""
    want = _app_key(name)
    if not want:
        return None
    words, best, best_score = want.split(), None, 0
    for n in names:
        k = _app_key(n)
        if not k or "uninstall" in k:
            continue
        if k == want:
            score = 100
        elif k.replace(" ", "") == want.replace(" ", ""):
            score = 95
        elif k.startswith(want + " ") or k.endswith(" " + want):
            score = 80 - len(k) / 100
        elif all(re.search(r"\b" + re.escape(w), k) for w in words):
            score = 60 - len(k) / 100
        else:
            continue
        if score > best_score:
            best, best_score = n, score
    return best


_WIN_APPS = {"at": 0, "apps": []}


def _windows_apps():
    """(name, launch target) for every Start-menu app: desktop programs and Microsoft Store apps."""
    if _WIN_APPS["apps"] and time.time() - _WIN_APPS["at"] < 300:
        return _WIN_APPS["apps"]
    apps = []
    try:     # Get-StartApps lists Store apps (WhatsApp, Apple Music...) too; launch them via shell:AppsFolder
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True, text=True, encoding="utf-8", timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
        data = json.loads(out) if out else []
        for a in data if isinstance(data, list) else [data]:
            if a.get("Name") and a.get("AppID"):
                apps.append((a["Name"], "shell:AppsFolder\\" + a["AppID"]))
    except Exception:
        pass
    for root in (os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
                 os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")):
        for dirpath, _, files in os.walk(root):
            for f in files:
                if f.lower().endswith((".lnk", ".url", ".appref-ms")):
                    apps.append((os.path.splitext(f)[0], os.path.join(dirpath, f)))
    _WIN_APPS.update(at=time.time(), apps=apps)
    return apps


def find_app(name):
    """Return (display name, launch target) for an installed app, or None. No app is started."""
    said = name.strip()
    alias = APP_ALIASES.get(SYSTEM, {}).get(_app_key(said), said)
    if SYSTEM == "Windows":
        if alias.endswith(":") or alias.lower() in ("explorer", "calc", "notepad", "mspaint", "cmd", "taskmgr", "control"):
            return alias, alias                         # built-ins and ms-settings: style URIs
        apps = _windows_apps()
        names = [a[0] for a in apps]
        hit = _best_app_match(alias, names) or (alias != said and _best_app_match(said, names))
        if hit:
            return hit, dict(apps)[hit]
        if shutil.which(alias):                         # something on PATH, e.g. 'wt', 'code'
            return alias, shutil.which(alias)
        return None
    if SYSTEM == "Darwin":
        names = {}
        for root in ("/Applications", "/System/Applications", "/System/Applications/Utilities",
                     "/Applications/Utilities", os.path.expanduser("~/Applications"),
                     "/System/Library/CoreServices"):
            try:
                for f in os.listdir(root):
                    if f.endswith(".app"):
                        names.setdefault(f[:-4], os.path.join(root, f))
            except OSError:
                pass
        hit = _best_app_match(alias, names) or (alias != said and _best_app_match(said, names))
        return (hit, names[hit]) if hit else None
    path = shutil.which(alias) or shutil.which(alias.lower())
    return (alias, path) if path else None


def open_app(name):
    name = name.strip().strip(".!?")
    if not name:
        return "Which app?"
    found = find_app(name)
    try:
        if found:
            label, target = found
            if SYSTEM == "Windows":
                if target.startswith("shell:AppsFolder"):
                    subprocess.Popen(["explorer.exe", target])     # Microsoft Store apps
                else:
                    os.startfile(target)          # ShellExecute with a fixed target: no shell to inject into
            elif SYSTEM == "Darwin":
                subprocess.run(["open", target], check=True, timeout=15)
            else:
                subprocess.Popen([target])
            return f"Opening {label}"
    except Exception:
        pass
    web = APP_WEB.get(_app_key(name))
    if web:
        webbrowser.open(web)
        return f"{name} isn't installed on this computer, so I opened it on the web."
    return f"I couldn't find an app called {name} on this computer."


def close_app(name):
    import psutil
    name = name.strip().lower()
    if len(name) < 3:
        return "Tell me the app's name, like 'close chrome'."
    killed, me = 0, os.getpid()
    for proc in psutil.process_iter(["name"]):
        pname = (proc.info.get("name") or "").lower()
        if proc.pid != me and name in pname:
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


def save_llm_key(key):
    """Store a Groq (gsk_...) or Gemini key in DATA_DIR/.env and switch to it right away.
    Lets the packaged app (e.g. ADU.exe on a new PC) go online without editing files."""
    key = key.strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{20,200}", key):
        raise ValueError("That doesn't look like an API key.")
    name = "GROQ_API_KEY" if key.startswith("gsk_") else "GEMINI_API_KEY"
    path = os.path.join(DATA_DIR, ".env")
    try:
        with open(path) as f:
            lines = [l for l in f.read().splitlines()
                     if not re.match(r"\s*(export\s+)?(GROQ_API_KEY|GEMINI_API_KEY)\s*=", l)]
    except OSError:
        lines = []
    lines.append(f"{name}={key}")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines) + "\n")
    if name == "GROQ_API_KEY":
        config.GROQ_API_KEY, config.LLM_PROVIDER = key, "groq"
    else:
        config.GEMINI_API_KEY, config.GROQ_API_KEY, config.LLM_PROVIDER = key, "", "gemini"
    config.LLM_KEY = key
    return config.LLM_PROVIDER


def brain_summary():
    parts = (["trained model"] if offline_brain() else []) + \
            ([f"{config.LLM_PROVIDER.capitalize()}"] if llm_ready() else [])
    return " + ".join(parts) if parts else "Basic mode"


def handle(command, history=None, mode="online"):
    """Offline model first (fast, private); LLM when unsure; keywords as last resort.
    mode="offline" never calls the internet LLM: only the trained model and keyword rules."""
    command = command.strip()
    if not command:
        return ""
    online = mode != "offline" and llm_ready()
    model = offline_brain()
    if model:
        label, conf = model.predict(command)
        label = _canon(label)
        if conf >= config.MIN_CONFIDENCE:
            if label in SKILL_INTENTS:
                return _run_skill(label, command)
            if model.responses.get(label) and not online:
                return random.choice(model.responses[label])
            if model.responses.get(label) and conf >= 0.8:
                return random.choice(model.responses[label])
    if online:
        try:
            return llm_agent(command, history)
        except Exception as e:                 # no internet, bad key, service down
            print(f"[ADU] Online brain failed ({e.__class__.__name__}: {e}); using the offline brain.")
            reply = rule_based(command)
            if reply.startswith("Basic mode"):
                return ("I can't reach the internet right now. Check the computer's connection, "
                        "or switch to Offline mode in the sidebar.")
            return reply
    return rule_based(command)


# ═════════════════════════════════════════════════════════════════════════════
# 6b. USERS + CHAT HISTORY — a SQLite database on this computer (adu.db)
# ═════════════════════════════════════════════════════════════════════════════
class SignInError(ValueError):
    pass


def normalize_phone(raw):
    """'+91 98765-43210' -> '+919876543210'. Raises SignInError if it isn't a phone number."""
    raw = (raw or "").strip()
    digits = re.sub(r"\D", "", raw)
    if not 10 <= len(digits) <= 15:
        raise SignInError("Enter a phone number with 10 to 15 digits.")
    return ("+" if raw.startswith("+") else "") + digits


def normalize_name(raw):
    name = re.sub(r"\s+", " ", (raw or "").strip())
    if not 1 <= len(name) <= 60:
        raise SignInError("Enter your name (up to 60 characters).")
    return name


class UserDB:
    """Everything personal ADU stores: users, sign-in sessions, and each user's chats.

    users     id, name, phone (unique), mode ('online'|'offline'|NULL), created, last_login
    sessions  token -> user_id (a random 43-char token the app keeps after sign-in)
    chats     id, user_id, title, created, updated
    messages  chat_id, role ('user'|'assistant'), text, ts

    Every chat query is filtered by user_id, so one user can never list, open,
    continue or delete another user's chats.
    """
    SESSION_DAYS = 90

    def __init__(self, path):
        import sqlite3
        self.path = path
        new = not os.path.exists(path)
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        if new:
            try:
                os.chmod(path, 0o600)              # phone numbers and chats: owner-only file
            except OSError:
                pass
        with self.lock, self.db:
            self.db.executescript("""
                PRAGMA journal_mode = WAL;
                PRAGMA foreign_keys = ON;
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    phone TEXT NOT NULL UNIQUE,
                    mode TEXT CHECK (mode IN ('online', 'offline')),
                    created REAL NOT NULL,
                    last_login REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created REAL NOT NULL,
                    last_seen REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS chats (
                    id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    created REAL NOT NULL,
                    updated REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS chats_by_user ON chats(user_id, updated);
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
                    role TEXT NOT NULL,
                    text TEXT NOT NULL,
                    ts REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS messages_by_chat ON messages(chat_id, id);
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
            """)

    # ── users & sessions ──────────────────────────────────
    @staticmethod
    def _user(row):
        return {"id": row["id"], "name": row["name"], "phone": row["phone"], "mode": row["mode"]}

    def sign_in(self, name, phone):
        """New phone number: creates the account. Known number: the name must match.
        Returns (token, user, created)."""
        import secrets
        import time
        name, phone = normalize_name(name), normalize_phone(phone)
        now = time.time()
        with self.lock, self.db:
            row = self.db.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
            created = row is None
            if created:
                cur = self.db.execute("INSERT INTO users (name, phone, created, last_login) VALUES (?,?,?,?)",
                                      (name, phone, now, now))
                row = self.db.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
            elif row["name"].casefold() != name.casefold():
                raise SignInError("This number is already registered under a different name.")
            else:
                self.db.execute("UPDATE users SET last_login = ? WHERE id = ?", (now, row["id"]))
            token = secrets.token_urlsafe(32)
            self.db.execute("INSERT INTO sessions (token, user_id, created, last_seen) VALUES (?,?,?,?)",
                            (token, row["id"], now, now))
            self.db.execute("DELETE FROM sessions WHERE last_seen < ?", (now - self.SESSION_DAYS * 86400,))
        return token, self._user(row), created

    def user_for_token(self, token):
        import time
        if not token:
            return None
        now = time.time()
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token = ? AND s.last_seen >= ?", (token, now - self.SESSION_DAYS * 86400)).fetchone()
            if row:
                self.db.execute("UPDATE sessions SET last_seen = ? WHERE token = ?", (now, token))
        return self._user(row) if row else None

    def sign_out(self, token):
        with self.lock, self.db:
            self.db.execute("DELETE FROM sessions WHERE token = ?", (token,))

    def set_mode(self, user_id, mode):
        if mode not in ("online", "offline"):
            raise SignInError("Mode must be 'online' or 'offline'.")
        with self.lock, self.db:
            self.db.execute("UPDATE users SET mode = ? WHERE id = ?", (mode, user_id))

    # ── chats (always scoped to one user) ─────────────────
    def list(self, user_id):
        with self.lock:
            rows = self.db.execute(
                "SELECT c.id, c.title, c.updated, COUNT(m.id) AS count FROM chats c "
                "LEFT JOIN messages m ON m.chat_id = c.id WHERE c.user_id = ? "
                "GROUP BY c.id ORDER BY c.updated DESC", (user_id,)).fetchall()
        return [dict(r) for r in rows]

    def get(self, user_id, cid):
        with self.lock:
            c = self.db.execute("SELECT * FROM chats WHERE id = ? AND user_id = ?", (cid, user_id)).fetchone()
            if not c:
                return None
            msgs = self.db.execute("SELECT role, text, ts FROM messages WHERE chat_id = ? ORDER BY id",
                                   (cid,)).fetchall()
        return {"id": c["id"], "title": c["title"], "created": c["created"], "updated": c["updated"],
                "messages": [dict(m) for m in msgs]}

    def add(self, user_id, cid, role, text, ts=None):
        """Append a message to one of this user's chats; creates a chat when cid is None
        (or isn't theirs). Returns the chat id."""
        import time
        import uuid
        now = ts or time.time()
        with self.lock, self.db:
            owned = cid and self.db.execute("SELECT 1 FROM chats WHERE id = ? AND user_id = ?",
                                            (cid, user_id)).fetchone()
            if not owned:
                cid = uuid.uuid4().hex[:12]
                title = re.sub(r"\s+", " ", text).strip()
                self.db.execute("INSERT INTO chats (id, user_id, title, created, updated) VALUES (?,?,?,?,?)",
                                (cid, user_id, title[:60] + ("…" if len(title) > 60 else ""), now, now))
            self.db.execute("INSERT INTO messages (chat_id, role, text, ts) VALUES (?,?,?,?)",
                            (cid, role, text, now))
            self.db.execute("UPDATE chats SET updated = ? WHERE id = ?", (now, cid))
        return cid

    def delete(self, user_id, cid):
        with self.lock, self.db:
            self.db.execute("DELETE FROM chats WHERE id = ? AND user_id = ?", (cid, user_id))

    # ── one-time import of the old shared adu_chats.json ──
    def import_legacy(self, user_id, json_path):
        """Moves chats saved before sign-in existed into this user's account (once).
        Called only for a sign-in on the computer itself, so a phone can't claim them."""
        if not os.path.exists(json_path):
            return 0
        with self.lock:
            done = self.db.execute("SELECT 1 FROM meta WHERE key = 'legacy_import'").fetchone()
        if done:
            return 0
        try:
            with open(json_path, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = {}
        n = 0
        with self.lock, self.db:
            for cid, c in old.items():
                if self.db.execute("SELECT 1 FROM chats WHERE id = ?", (cid,)).fetchone():
                    continue
                self.db.execute("INSERT INTO chats (id, user_id, title, created, updated) VALUES (?,?,?,?,?)",
                                (cid, user_id, c.get("title", "Chat"), c.get("created", 0), c.get("updated", 0)))
                self.db.executemany("INSERT INTO messages (chat_id, role, text, ts) VALUES (?,?,?,?)",
                                    [(cid, m["role"], m["text"], m.get("ts", 0)) for m in c.get("messages", [])])
                n += 1
            self.db.execute("INSERT INTO meta (key, value) VALUES ('legacy_import', ?)", (str(user_id),))
        os.replace(json_path, json_path + ".imported")
        return n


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
        return listen_once(self.recognizer).lower()


def listen_once(recognizer=None):
    """Record one phrase from the microphone and return the text ('' if nothing understood).
    Used by voice mode and by the mic button in the desktop app's window."""
    import speech_recognition as sr
    recognizer = recognizer or sr.Recognizer()
    with sr.Microphone() as source:
        recognizer.adjust_for_ambient_noise(source, duration=0.4)
        print("🎙️  Listening...")
        try:
            audio = recognizer.listen(source, timeout=6, phrase_time_limit=8)
        except sr.WaitTimeoutError:
            return ""
    try:
        text = recognizer.recognize_google(audio, language=config.LANGUAGE)
        print(f"🗣️  You: {text}")
        return text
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
# Home-screen icon for phones (assets/icon-192.png, made by packaging/make_icons.py).
ICON_PNG_B64 = (
    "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"
)

HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="ADU">
<meta name="theme-color" content="#0b0c10">
<link rel="manifest" href="manifest.webmanifest">
<link rel="apple-touch-icon" href="icon.png">
<link rel="icon" href="icon.png">
<title>ADU</title>
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
[hidden]{display:none!important}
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

/* ── Phone safe areas (notch / status bar in the phone app) ── */
.side-top{padding-top:calc(16px + env(safe-area-inset-top))}
.top{padding-top:calc(12px + env(safe-area-inset-top))}
.side-foot{padding-bottom:calc(12px + env(safe-area-inset-bottom))}
.phone-btn{margin:0 12px 10px;display:flex;align-items:center;gap:10px;padding:9px 12px;border-radius:10px;
  font-size:13.5px;color:var(--muted);transition:background .15s,color .15s}
.phone-btn:hover{background:var(--panel);color:var(--text)}
.phone-btn .ico{width:16px;height:16px}
.me{display:flex;align-items:center;gap:10px;flex:1;min-width:0}
.me-av{width:32px;height:32px;border-radius:50%;flex:none;display:grid;place-items:center;font-weight:650;
  font-size:13px;color:#fff;background:linear-gradient(135deg,var(--accent),var(--accent-2))}
.me-txt{min-width:0;display:flex;flex-direction:column;line-height:1.3}
.me-txt b{font-size:13.5px;color:var(--text);font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.me-txt .st{display:flex;align-items:center;gap:6px;min-width:0}
#status{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mode-pill{font-size:12px;font-weight:600;padding:4px 9px;border-radius:999px;border:1px solid var(--line);
  color:var(--muted);white-space:nowrap}
.mode-pill:hover{color:var(--text);border-color:#34405a}
.mode-pill.online{color:var(--ok);border-color:rgba(63,207,142,.35)}
.mode-pill.offline{color:var(--warn);border-color:rgba(245,165,36,.35)}
.side-foot .icon-btn{width:32px;height:32px}

/* ── Dialogs: "Connect phone" on the computer, "Connect" on the phone ── */
.modal{position:fixed;inset:0;z-index:50;display:grid;place-items:center;padding:20px;
  background:rgba(4,5,8,.72);backdrop-filter:blur(6px);-webkit-backdrop-filter:blur(6px)}
.modal[hidden]{display:none}
.card{position:relative;width:100%;max-width:560px;background:var(--panel);border:1px solid var(--line);
  border-radius:18px;padding:26px;box-shadow:0 20px 60px rgba(0,0,0,.45);animation:rise .2s ease;
  max-height:calc(100vh - 40px);overflow:auto}
.card h3{font-size:19px;font-weight:650;margin-bottom:4px}
.card .sub{color:var(--muted);font-size:14px;margin-bottom:18px}
.card .close{position:absolute;top:12px;right:12px}
.pair-grid{display:grid;grid-template-columns:190px 1fr;gap:22px;align-items:start}
.qr{background:#fff;border-radius:12px;padding:8px;aspect-ratio:1;display:grid;place-items:center}
.qr svg{width:100%;height:auto;display:block}
.qr.none{background:var(--panel-2);color:var(--faint);font-size:12.5px;text-align:center;padding:14px}
.steps{list-style:none;display:flex;flex-direction:column;gap:14px;font-size:14px;color:#c9cfdb}
.steps b{color:var(--text);display:block;margin-bottom:4px}
.kv{display:flex;align-items:center;gap:8px;margin-top:6px}
.kv span{color:var(--muted);font-size:12.5px;width:58px;flex:none}
.kv code{font:600 15px/1.2 ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.04em;color:var(--text);
  background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:6px 9px;user-select:all;-webkit-user-select:all}
.fine{font-size:12.5px;color:var(--faint);margin-top:18px}
.conn{max-width:400px;text-align:center}
.conn .logo{width:52px;height:52px;border-radius:15px;font-size:18px;margin:0 auto 16px}
.field{display:block;text-align:left;margin-bottom:12px}
.field span{display:block;font-size:12.5px;color:var(--muted);margin:0 0 5px 2px}
.field input{width:100%;background:var(--bg);border:1px solid var(--line);border-radius:11px;padding:12px 13px;
  color:var(--text);font:inherit;font-size:16px;outline:none}
.field input:focus{border-color:var(--accent)}
#cKey{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;letter-spacing:.08em;text-transform:uppercase}
.err{color:var(--danger);font-size:13.5px;min-height:20px;margin:2px 0 8px;text-align:left}
.primary{width:100%;padding:12px;border-radius:11px;font-weight:600;color:#fff;
  background:linear-gradient(135deg,var(--accent),var(--accent-2))}
.primary:disabled{opacity:.6;cursor:default}
.modes{display:grid;gap:10px;text-align:left;margin-top:4px}
.mode-opt{display:flex;gap:14px;align-items:flex-start;padding:14px;border-radius:14px;border:1px solid var(--line);
  background:var(--bg);text-align:left;transition:border-color .15s,background .15s}
.mode-opt:hover{border-color:#34405a;background:var(--panel-2)}
.mode-opt.sel{border-color:var(--accent);background:rgba(91,141,239,.08)}
.mode-opt .mi{width:38px;height:38px;border-radius:11px;flex:none;display:grid;place-items:center}
.mode-opt .mi .ico{width:20px;height:20px}
.mode-opt.on .mi{background:rgba(63,207,142,.12);color:var(--ok)}
.mode-opt.off .mi{background:rgba(245,165,36,.12);color:var(--warn)}
.mode-opt b{display:block;font-size:15px;margin-bottom:2px;color:var(--text)}
#onlineName{display:inline;color:var(--text)}
.mode-opt span{display:block;font-size:13.5px;color:var(--muted)}
.keyform{margin-top:18px;text-align:left}
.mode-opt em{display:block;font-style:normal;font-size:12.5px;color:var(--warn);margin-top:6px}
@media (max-width:560px){
  .card{padding:22px 18px}
  .pair-grid{grid-template-columns:1fr}
  .qr{max-width:200px;margin:0 auto}
}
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
  <symbol id="i-phone" viewBox="0 0 24 24"><rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/></symbol>
  <symbol id="i-x" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></symbol>
  <symbol id="i-globe" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></symbol>
  <symbol id="i-chip" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/><path d="M10 2v4M14 2v4M10 18v4M14 18v4M2 10h4M2 14h4M18 10h4M18 14h4"/></symbol>
  <symbol id="i-out" viewBox="0 0 24 24"><path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3M10 17l-5-5 5-5M5 12h11"/></symbol>
  <symbol id="i-link" viewBox="0 0 24 24"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/></symbol>
</svg>

<aside class="side" id="side">
  <div class="side-top">
    <div class="brand"><div class="logo">AD</div>ADU</div>
  </div>
  <button class="new-btn" id="newBtn"><svg class="ico"><use href="#i-plus"/></svg>New chat</button>
  <label class="search"><svg class="ico"><use href="#i-search"/></svg>
    <input id="q" type="search" placeholder="Search chats" autocomplete="off"></label>
  <nav class="chats" id="chats"></nav>
  <button class="phone-btn" id="phoneBtn" hidden><svg class="ico"><use href="#i-phone"/></svg>Connect phone</button>
  <div class="side-foot">
    <div class="me">
      <span class="me-av" id="meAv">?</span>
      <div class="me-txt"><b id="meName">Not signed in</b>
        <span class="st"><span class="dot" id="dot"></span><span id="status">Connecting…</span></span></div>
    </div>
    <button class="mode-pill" id="modeBtn" hidden title="Switch between Online and Offline"></button>
    <button class="icon-btn" id="outBtn" hidden title="Sign out" aria-label="Sign out"><svg class="ico"><use href="#i-out"/></svg></button>
  </div>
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
        <button class="sug"><b>Open Safari</b><span>Launch an app on your computer</span></button>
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
    <div class="hint" id="hint">ADU runs on your computer and can open and close apps on it.</div>
  </footer>
</main>

<div class="modal" id="pairModal" hidden role="dialog" aria-modal="true" aria-labelledby="pairTitle">
  <div class="card">
    <button class="icon-btn close" data-close aria-label="Close"><svg class="ico"><use href="#i-x"/></svg></button>
    <h3 id="pairTitle">Use ADU on your phone</h3>
    <p class="sub">Keep your phone on the same Wi-Fi as this computer, with ADU running here.</p>
    <div class="pair-grid">
      <div class="qr" id="qr"></div>
      <ol class="steps">
        <li><b>With the ADU phone app</b>Open it, enter this address, then sign in with your name and phone number:
          <div class="kv"><span>Address</span><code id="pAddr">…</code></div></li>
        <li><b>Without the app</b>Scan the QR code with your phone's camera. ADU opens in the browser; use
          “Add to Home Screen” to keep it like an app.</li>
      </ol>
    </div>
    <p class="fine">Commands you send from the phone run on this computer. Each person's chats are private to their account.</p>
  </div>
</div>

<div class="modal" id="signModal" hidden role="dialog" aria-modal="true" aria-labelledby="signTitle">
  <form class="card conn" id="signForm" novalidate>
    <div class="logo">AD</div>
    <h3 id="signTitle">Sign in to ADU</h3>
    <p class="sub">New here? Signing in with your number creates your account. Your chats are only visible to you.</p>
    <label class="field" id="addrField"><span>Computer address</span>
      <input id="sAddr" inputmode="url" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" placeholder="192.168.1.5:5050"></label>
    <label class="field"><span>Name</span>
      <input id="sName" autocomplete="name" autocapitalize="words" maxlength="60" placeholder="Your name"></label>
    <label class="field"><span>Phone number</span>
      <input id="sPhone" type="tel" inputmode="tel" autocomplete="tel" maxlength="20" placeholder="+91 98765 43210"></label>
    <p class="err" id="sErr" role="alert"></p>
    <button class="primary" id="sBtn" type="submit">Continue</button>
    <p class="fine" id="sFine">Your name and number are saved only on the computer running ADU.</p>
  </form>
</div>

<div class="modal" id="modeModal" hidden role="dialog" aria-modal="true" aria-labelledby="modeTitle">
  <div class="card conn">
    <button class="icon-btn close" data-close id="modeClose" aria-label="Close"><svg class="ico"><use href="#i-x"/></svg></button>
    <h3 id="modeTitle">How should ADU work for you?</h3>
    <p class="sub">You can change this any time from the bottom of the sidebar.</p>
    <div class="modes">
      <button class="mode-opt on" data-mode="online">
        <span class="mi"><svg class="ico"><use href="#i-globe"/></svg></span>
        <span><b>Connect to the internet</b><span>Smartest answers, using <span id="onlineName">an online AI</span>. The computer running ADU needs internet.</span>
          <em id="onlineNote" hidden>No API key on the computer yet, so ADU will fall back to basic commands.</em></span>
      </button>
      <button class="mode-opt off" data-mode="offline">
        <span class="mi"><svg class="ico"><use href="#i-chip"/></svg></span>
        <span><b>Run the offline assistant</b><span>Uses only ADU's own trained model on your computer. Works without internet; understands fewer things.</span>
          <em id="offlineNote" hidden>No trained model yet: only basic commands like “open Safari”, time and date.</em></span>
      </button>
    </div>
    <form id="keyForm" class="keyform" hidden novalidate>
      <label class="field"><span>To go online, paste a Groq or Gemini API key</span>
        <input id="kIn" type="password" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="gsk_…  or  AIza…"></label>
      <p class="err" id="kErr" role="alert"></p>
      <button class="primary" id="kBtn" type="submit">Save key</button>
      <p class="fine">Free keys: console.groq.com/keys or aistudio.google.com/apikey. Saved only on this computer.</p>
    </form>
  </div>
</div>

<script>
const $ = id => document.getElementById(id);
const thread=$('thread'), scroller=$('scroll'), welcome=$('welcome'), inp=$('inp'),
      sendBtn=$('sendBtn'), micBtn=$('micBtn'), spkBtn=$('spkBtn'), chatsEl=$('chats');
let chats=[], current=null, busy=false, filter='';
const ls = {
  get: k => { try{ return localStorage.getItem(k) || ''; }catch(e){ return ''; } },
  set: (k, v) => { try{ v ? localStorage.setItem(k, v) : localStorage.removeItem(k); }catch(e){} },
};
let speakerOn = ls.get('adu.spk') === '1';

// Where ADU's server is. In the browser or the desktop app it's this page's own server.
// In the phone app (Capacitor) it's the computer you entered, e.g. http://192.168.1.5:5050
const CAP = window.Capacitor;
const IN_APP = !!(CAP && CAP.isNativePlatform && CAP.isNativePlatform());
let BASE = IN_APP ? ls.get('adu.base') : '';
let TOKEN = ls.get('adu.token');      // this device's sign-in session
let ME = null, HEALTH = null;

// ── helpers ───────────────────────────────────────────
const esc = s => s.replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const linkify = s => esc(s).replace(/(https?:\/\/[^\s<]+)/g,'<a href="$1" target="_blank" rel="noopener">$1</a>');
const fmtTime = ts => new Date(ts*1000).toLocaleTimeString([], {hour:'numeric', minute:'2-digit'});
const icon = (id, cls='ico') => `<svg class="${cls}"><use href="#${id}"/></svg>`;
class NeedsSignIn extends Error {}
class ApiError extends Error {}
async function api(path, opts={}, timeout=90000){
  if(IN_APP && !BASE) throw new NeedsSignIn('');
  const headers = {'Content-Type':'application/json'};
  if(TOKEN) headers['Authorization'] = 'Bearer ' + TOKEN;
  let timer;
  const late = new Promise((_, rej) => { timer = setTimeout(() => rej(new Error('timeout')), timeout); });
  try{
    const r = await Promise.race([fetch(BASE + path, {...opts, headers}), late]);
    if(r.status === 401) throw new NeedsSignIn('');
    if(!r.ok){
      const d = await r.json().catch(() => ({}));
      throw new ApiError(d.error || ('Error ' + r.status));
    }
    return await r.json();
  }finally{ clearTimeout(timer); }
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
  if(!ME){ chats=[]; renderChats(); return; }
  try{ chats = await api('/api/chats'); }catch(e){ chats=[]; if(e instanceof NeedsSignIn) signedOut(); }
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
  if(!ME){ showSignIn(''); return; }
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
    if(e instanceof NeedsSignIn){ signedOut(); reply = 'Please sign in again, then send that again.'; }
    else reply = IN_APP || !(HEALTH && HEALTH.local)
      ? 'Can’t reach ADU on your computer. Check that ADU is open there and both devices are on the same Wi-Fi.'
      : 'Can’t reach ADU on your computer. Make sure it’s running (python adu.py), then try again.';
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
// Phone app: native text-to-speech plugin. Browser / desktop window: Web Speech synthesis.
const NativeTTS = IN_APP && ((window.capacitorTextToSpeech || {}).TextToSpeech || (CAP.Plugins || {}).TextToSpeech);
function paintSpk(){
  spkBtn.classList.toggle('on', speakerOn);
  spkBtn.innerHTML = icon(speakerOn?'i-vol':'i-mute');
  spkBtn.title = speakerOn ? 'Reading replies aloud (click to mute)' : 'Read replies aloud';
}
function hush(){
  if(NativeTTS) NativeTTS.stop().catch(()=>{});
  else window.speechSynthesis?.cancel();
}
spkBtn.addEventListener('click', () => {
  speakerOn=!speakerOn; paintSpk();
  ls.set('adu.spk', speakerOn?'1':'0');
  if(!speakerOn) hush();
});
function say(text, force){
  if(!speakerOn && !force) return;
  if(NativeTTS){
    NativeTTS.stop().catch(()=>{}).then(() => NativeTTS.speak({text, lang:'en-IN', rate:1.0}).catch(()=>{}));
    return;
  }
  if(!window.speechSynthesis) return;
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text); u.rate=1.03;
  speechSynthesis.speak(u);
}
paintSpk();

// ── mic ───────────────────────────────────────────────
// Desktop app: Python listens through the computer's mic (window.pywebview.api.listen).
// Phone app: native speech-recognition plugin. Browser: Web Speech API (Chrome, Safari).
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
const NativeSR = IN_APP && ((window.capacitorSpeechRecognition || {}).SpeechRecognition || (CAP.Plugins || {}).SpeechRecognition);
const desktopMic = () => !!(window.pywebview && window.pywebview.api && window.pywebview.api.listen);
let listening = null, stopListening = () => {};
function paintMic(){
  const ok = desktopMic() || NativeSR || SpeechRec;
  micBtn.style.opacity = ok ? '' : .4;
  micBtn.title = ok ? 'Speak' : 'Voice input isn’t available in this browser — try Chrome';
}
window.addEventListener('pywebviewready', paintMic);
paintMic();
function recUI(on, placeholder){
  micBtn.classList.toggle('rec', on);
  inp.placeholder = placeholder || (on ? 'Listening…' : 'Message ADU…');
}
function heardNothing(msg){
  recUI(false, msg || 'Didn’t catch that. Tap the mic and try again.');
  setTimeout(() => { if(!listening) inp.placeholder = 'Message ADU…'; }, 3000);
}
micBtn.addEventListener('click', () => {
  if(busy) return;
  if(listening){ stopListening(); return; }
  if(desktopMic()) return desktopListen();
  if(NativeSR) return nativeListen();
  if(SpeechRec) return webListen();
  alert('Voice input isn’t available here. Open ADU in Chrome, or use the ADU app.');
});

async function desktopListen(){
  listening = 'desktop'; stopListening = () => {};     // Python stops by itself after a pause
  recUI(true);
  let res;
  try{ res = await window.pywebview.api.listen(); }catch(e){ res = {error: String(e)}; }
  listening = null;
  if(res && res.text){ recUI(false); send(res.text); }
  else if(res && res.error) heardNothing('Mic problem: ' + res.error);
  else heardNothing();
}

async function nativeListen(){
  const SR = NativeSR;
  try{
    const a = await SR.available();
    if(!a.available){ alert('Speech recognition isn’t available on this phone.'); return; }
    let p = await SR.checkPermissions();
    if(p.speechRecognition !== 'granted') p = await SR.requestPermissions();
    if(p.speechRecognition !== 'granted'){
      alert('To talk to ADU, allow Microphone and Speech Recognition for ADU in your phone’s Settings.'); return;
    }
  }catch(e){ alert('Voice input failed: ' + (e.message || e)); return; }
  let text = '', idle;
  const finish = async () => {
    clearTimeout(idle);
    if(listening !== 'native') return;
    listening = null;
    try{ await SR.stop(); }catch(e){}
    try{ await SR.removeAllListeners(); }catch(e){}
    if(text.trim()){ recUI(false); send(text); } else heardNothing();
  };
  listening = 'native'; stopListening = finish;
  recUI(true);
  try{ await SR.removeAllListeners(); }catch(e){}
  await SR.addListener('partialResults', d => {
    const m = (d.matches || [])[0];
    if(m){ text = m; inp.value = m; autosize(); }
    clearTimeout(idle); idle = setTimeout(finish, 1500);   // send after a short pause
  });
  await SR.addListener('listeningState', d => { if(d.status === 'stopped') finish(); });
  idle = setTimeout(finish, 8000);
  try{ await SR.start({language:'en-IN', maxResults:1, partialResults:true, popup:false}); }
  catch(e){ finish(); }
}

function webListen(){
  const rec = new SpeechRec(); rec.lang='en-IN'; rec.interimResults=true; rec.continuous=false;
  listening = 'web'; stopListening = () => rec.stop();
  recUI(true);
  let finalText='';
  rec.onresult = e => {
    let t=''; for(const r of e.results){ t+=r[0].transcript; if(r.isFinal) finalText=t; }
    inp.value=t; autosize();
  };
  rec.onend = () => {
    listening = null; recUI(false);
    if((finalText||inp.value).trim()) send(finalText||inp.value);
  };
  rec.onerror = () => { listening = null; recUI(false); };
  rec.start();
}

// ── mobile sidebar ────────────────────────────────────
function closeSide(){ document.body.classList.remove('side-open'); }
$('menuBtn').addEventListener('click', () => document.body.classList.toggle('side-open'));
$('scrim').addEventListener('click', closeSide);

// ── "Connect phone" on the computer ───────────────────
const pairModal=$('pairModal'), signModal=$('signModal'), modeModal=$('modeModal');
function openModal(m){ m.hidden = false; }
function closeModal(m){ m.hidden = true; }
pairModal.addEventListener('click', e => { if(e.target === pairModal || e.target.closest('[data-close]')) closeModal(pairModal); });
modeModal.addEventListener('click', e => {
  if(ME && ME.mode && (e.target === modeModal || e.target.closest('[data-close]'))) closeModal(modeModal);
});
document.addEventListener('keydown', e => {
  if(e.key !== 'Escape') return;
  closeModal(pairModal);
  if(ME && ME.mode) closeModal(modeModal);
});
$('phoneBtn').addEventListener('click', async () => {
  closeSide();
  try{
    const d = await api('/api/connect-info', {}, 8000);
    const qr = $('qr');
    qr.classList.toggle('none', !d.qr);
    qr.innerHTML = d.qr || 'Install the “qrcode” package to show a QR code here.';
    $('pAddr').textContent = d.address;
    openModal(pairModal);
  }catch(e){ alert('Couldn’t get the connection details from ADU.'); }
});

// ── sign-in: name + phone number ──────────────────────
function showSignIn(msg){
  closeModal(modeModal); closeModal(pairModal);
  $('addrField').hidden = !IN_APP;              // in a browser the address is this page
  if(IN_APP && !$('sAddr').value) $('sAddr').value = BASE.replace(/^http:\/\//, '');
  $('sErr').textContent = msg || '';
  openModal(signModal);
  if(!('ontouchstart' in window)) setTimeout(() => {
    const first = IN_APP && !$('sAddr').value ? $('sAddr') : $('sName').value ? $('sPhone') : $('sName');
    first.focus();
  }, 50);
}
function normAddress(raw){
  let a = raw.trim();
  if(!a) return '';
  if(!/^https?:\/\//i.test(a)) a = 'http://' + a;
  const u = new URL(a);
  return u.protocol + '//' + u.hostname + ':' + (u.port || '5050');
}
$('signForm').addEventListener('submit', async e => {
  e.preventDefault();
  const name = $('sName').value.trim().replace(/\s+/g, ' '), phone = $('sPhone').value.trim();
  const err = m => { $('sErr').textContent = m; };
  let base = '';
  if(IN_APP){
    try{ base = normAddress($('sAddr').value); }catch(x){ base = ''; }
    if(!base) return err('Enter the computer’s address. On the computer, open ADU and click Connect phone to see it.');
  }
  if(!name) return err('Enter your name.');
  const digits = phone.replace(/\D/g, '');
  if(digits.length < 10 || digits.length > 15) return err('Enter a phone number with 10 to 15 digits.');
  const btn = $('sBtn'), oldBase = BASE;
  btn.disabled = true; btn.textContent = 'Signing in…'; err('');
  BASE = base;
  try{
    try{ HEALTH = await api('/health', {}, 8000); }
    catch(x){ throw new ApiError('Can’t reach ' + (IN_APP ? base.replace(/^http:\/\//, '') : 'ADU') +
      '. Check that ADU is open on the computer and both devices are on the same Wi-Fi.'); }
    const d = await api('/api/auth/signin', {method:'POST', body: JSON.stringify({name, phone})}, 15000);
    TOKEN = d.token; ME = d.user;
    ls.set('adu.token', TOKEN);
    if(IN_APP) ls.set('adu.base', BASE);
    $('sPhone').value = '';
    closeModal(signModal);
    signedIn();
  }catch(x){
    BASE = oldBase;
    err(x instanceof ApiError ? x.message : 'Something went wrong. Try again.');
  }finally{ btn.disabled = false; btn.textContent = 'Continue'; }
});
$('outBtn').addEventListener('click', async () => {
  if(!confirm(`Sign out ${ME ? ME.name : ''}?`)) return;
  try{ await api('/api/auth/signout', {method:'POST'}, 8000); }catch(e){}
  signedOut();
});
function signedOut(){
  TOKEN = ''; ME = null; ls.set('adu.token', '');
  chats = []; current = null; hush();
  if(location.hash) history.replaceState(null, '', location.pathname);
  renderChats(); renderThread(); paintMe();
  showSignIn('');
}
function signedIn(){
  paintMe();
  current = null; renderThread();
  loadChats();
  if(!ME.mode) showMode(); else inp.focus();
  const m = location.hash.match(/^#c=(\w+)/); if(m) openChat(m[1]);
}

// ── Online / Offline, chosen per user ─────────────────
function showMode(){
  const h = HEALTH || {};
  $('onlineName').textContent = h.online_brain || 'an online AI';
  $('onlineNote').hidden = !!h.online_ready;
  $('offlineNote').hidden = !!h.offline_model;
  modeModal.querySelectorAll('.mode-opt').forEach(b => b.classList.toggle('sel', !!ME && b.dataset.mode === ME.mode));
  $('modeClose').hidden = !(ME && ME.mode);
  $('keyForm').hidden = !(h.local && !h.online_ready);
  $('kErr').textContent = '';
  openModal(modeModal);
}
$('keyForm').addEventListener('submit', async e => {
  e.preventDefault();
  const key = $('kIn').value.trim(), btn = $('kBtn');
  if(!key){ $('kErr').textContent = 'Paste your API key first.'; return; }
  btn.disabled = true; btn.textContent = 'Saving…';
  try{
    const d = await api('/api/settings/llm-key', {method:'POST', body: JSON.stringify({key})}, 10000);
    HEALTH = {...(HEALTH || {}), online_ready: d.online_ready, online_brain: d.online_brain};
    $('kIn').value = '';
    showMode(); paintMe();
  }catch(x){
    if(x instanceof NeedsSignIn) signedOut(); else $('kErr').textContent = x.message || 'Couldn’t save the key.';
  }finally{ btn.disabled = false; btn.textContent = 'Save key'; }
});
modeModal.querySelectorAll('.mode-opt').forEach(b => b.addEventListener('click', async () => {
  try{
    ME = await api('/api/me/mode', {method:'POST', body: JSON.stringify({mode: b.dataset.mode})}, 8000);
    closeModal(modeModal); paintMe(); inp.focus();
  }catch(e){
    if(e instanceof NeedsSignIn) signedOut(); else alert('Couldn’t change the mode: ' + e.message);
  }
}));
$('modeBtn').addEventListener('click', () => { closeSide(); showMode(); });

// ── who's signed in + status ──────────────────────────
function paintMe(){
  const h = HEALTH || {}, dot = $('dot'), st = $('status'), mb = $('modeBtn');
  $('meName').textContent = ME ? ME.name : 'Not signed in';
  $('meAv').textContent = ME ? ME.name.trim().charAt(0).toUpperCase() : '?';
  $('outBtn').hidden = !ME;
  mb.hidden = !ME || !ME.mode;
  $('phoneBtn').hidden = !h.local;
  welcome.querySelector('h2').textContent = ME ? `How can I help, ${ME.name.split(' ')[0]}?` : 'How can I help?';
  if(!HEALTH){ dot.className = 'dot err'; st.textContent = IN_APP ? 'Can’t reach your computer' : 'ADU not reachable'; return; }
  const where = h.local ? '' : ` · ${h.computer || 'computer'}`;
  if(ME && ME.mode === 'offline'){
    mb.textContent = 'Offline'; mb.className = 'mode-pill offline';
    dot.className = 'dot ' + (h.offline_model ? 'ok' : 'warn');
    st.textContent = (h.offline_model ? 'Trained model' : 'Basic commands') + where;
  }else{
    mb.textContent = 'Online'; mb.className = 'mode-pill online';
    dot.className = 'dot ' + (h.online_ready ? 'ok' : 'warn');
    st.textContent = (h.online_ready ? (h.online_brain || 'Online') : 'No API key') + where;
  }
  $('hint').textContent = h.local ? 'ADU runs on your computer and can open and close apps on it.'
                                  : `Commands run on ${h.computer || 'your computer'}. ADU can open and close apps there.`;
}

(async () => {
  renderThread();
  try{ HEALTH = await api('/health', {}, 8000); }catch(e){ HEALTH = null; }
  if(!HEALTH){
    paintMe();
    showSignIn(IN_APP && BASE ? 'Can’t reach ' + BASE.replace(/^http:\/\//, '') + '. Is ADU open on your computer, on the same Wi-Fi?' : '');
    return;
  }
  if(TOKEN){
    try{ ME = await api('/api/me', {}, 8000); }catch(e){ ME = null; }
  }
  if(ME) signedIn(); else { paintMe(); showSignIn(''); }
})();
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


def _qr_svg(text):
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return None
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathFillImage, box_size=10, border=2)
    import io
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode()


def create_app(port):
    """The web app: chat UI + JSON API.

    Sign-in protocol (name + phone number):
      POST /api/auth/signin  {name, phone}  -> {token, user}   new number = new account;
                                                               known number = name must match
      Every other /api call sends  Authorization: Bearer <token>  and only sees that user's chats.
      POST /api/auth/signout                -> ends this session
      GET  /api/me, POST /api/me/mode {mode: "online"|"offline"}
    """
    import time
    from flask import Flask, request, jsonify, g
    app = Flask(__name__)
    db = UserDB(os.path.join(DATA_DIR, "adu.db"))
    legacy_json = os.path.join(DATA_DIR, "adu_chats.json")
    failures = {}                                   # ip -> times of recent failed sign-ins
    public = {"/", "/manifest.webmanifest", "/icon.png", "/health", "/api/auth/signin", "/api/connect-info"}

    def is_local():
        # Also check the Host header, so a web page can't pose as local through DNS rebinding.
        host = request.host.rsplit(":", 1)[0].strip("[]").lower()
        return request.remote_addr in ("127.0.0.1", "::1", "::ffff:127.0.0.1") and \
            host in ("localhost", "127.0.0.1", "::1")

    def bearer():
        h = request.headers.get("Authorization", "")
        return h[7:].strip() if h.lower().startswith("bearer ") else ""

    @app.before_request
    def require_sign_in():
        if request.path in public:
            return None
        g.user = db.user_for_token(bearer())
        if not g.user:
            return jsonify(error="Please sign in."), 401
        return None

    @app.route("/")
    def index():
        return HTML, 200, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-cache"}

    @app.route("/icon.png")
    def icon():
        import base64
        return base64.b64decode(ICON_PNG_B64), 200, {"Content-Type": "image/png",
                                                     "Cache-Control": "max-age=86400"}

    @app.route("/manifest.webmanifest")
    def manifest():
        return jsonify(name=config.ASSISTANT_NAME, short_name=config.ASSISTANT_NAME, start_url="./",
                       display="standalone", background_color="#0b0c10", theme_color="#0b0c10",
                       icons=[{"src": "icon.png", "sizes": "192x192", "type": "image/png",
                               "purpose": "any maskable"}])

    @app.route("/health")
    def health():
        return jsonify(ok=True, name=config.ASSISTANT_NAME, computer=socket.gethostname().split(".")[0],
                       local=is_local(), online_ready=llm_ready(), online_brain=config.LLM_PROVIDER.capitalize(),
                       offline_model=bool(offline_brain()))

    @app.route("/api/connect-info")
    def connect_info():
        address = f"{_local_ip()}:{port}"
        link = f"http://{address}/"
        return jsonify(address=address, link=link, qr=_qr_svg(link))

    # ── sign-in ───────────────────────────────────────
    @app.route("/api/auth/signin", methods=["POST"])
    def signin():
        ip, now = request.remote_addr, time.time()
        recent = [t for t in failures.get(ip, []) if now - t < 60]
        if len(recent) >= 10:
            failures[ip] = recent
            return jsonify(error="Too many attempts. Wait a minute and try again."), 429
        data = request.get_json(silent=True) or {}
        try:
            token, user, created = db.sign_in(data.get("name"), data.get("phone"))
        except SignInError as e:
            failures[ip] = recent + [now]
            return jsonify(error=str(e)), 400
        imported = db.import_legacy(user["id"], legacy_json) if is_local() else 0
        return jsonify(token=token, user=user, created=created, imported=imported)

    @app.route("/api/auth/signout", methods=["POST"])
    def signout():
        db.sign_out(bearer())
        return jsonify(ok=True)

    @app.route("/api/settings/llm-key", methods=["POST"])
    def set_llm_key():
        # Only from the computer itself: the key is for this machine.
        if not is_local():
            return jsonify(error="Add the API key on the computer running ADU."), 403
        try:
            save_llm_key((request.get_json(silent=True) or {}).get("key") or "")
        except ValueError as e:
            return jsonify(error=str(e)), 400
        return jsonify(ok=True, online_ready=llm_ready(), online_brain=config.LLM_PROVIDER.capitalize())

    @app.route("/api/me")
    def me():
        return jsonify(g.user)

    @app.route("/api/me/mode", methods=["POST"])
    def set_mode():
        mode = (request.get_json(silent=True) or {}).get("mode")
        try:
            db.set_mode(g.user["id"], mode)
        except SignInError as e:
            return jsonify(error=str(e)), 400
        return jsonify(dict(g.user, mode=mode))

    # ── this user's chats ─────────────────────────────
    @app.route("/api/chats")
    def list_chats():
        return jsonify(db.list(g.user["id"]))

    @app.route("/api/chats/<cid>", methods=["GET", "DELETE"])
    def one_chat(cid):
        if request.method == "DELETE":
            db.delete(g.user["id"], cid)
            return jsonify(ok=True)
        c = db.get(g.user["id"], cid)
        return (jsonify(c), 200) if c else (jsonify(error="not found"), 404)

    @app.route("/chat", methods=["POST"])
    def chat():
        data = request.get_json(silent=True) or {}
        command = (data.get("command") or "").strip()
        if not command:
            return jsonify(reply="")
        uid = g.user["id"]
        prev = db.get(uid, data.get("chat_id") or "")
        history = prev["messages"] if prev else []
        try:
            reply = handle(command, history, mode=g.user["mode"] or "online")
        except Exception as e:
            reply = f"Something went wrong: {e}"
        cid = db.add(uid, prev and prev["id"], "user", command)
        db.add(uid, cid, "assistant", reply)
        return jsonify(reply=reply, chat_id=cid, title=db.get(uid, cid)["title"])

    return app


def _port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def _adu_running(port):
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://localhost:{port}/health", timeout=1.5) as r:
            return json.load(r).get("ok") is True
    except Exception:
        return False


def start_server_thread(port):
    """Serve the app in a background thread (used by the desktop app). Returns the server."""
    from werkzeug.serving import make_server
    srv = make_server("0.0.0.0", port, create_app(port), threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def run_server(open_browser=True):
    ip, port = _local_ip(), config.PORT
    app = create_app(port)
    _startup_notice()
    print("\n" + "=" * 52)
    print(f"  {config.ASSISTANT_NAME} is running!")
    print(f"  This computer : http://localhost:{port}")
    print(f"  Your phone    : ADU app (address {ip}:{port}), or http://{ip}:{port}")
    print("  Sign in with your name + phone number (phone and computer on the same Wi-Fi)")
    print("=" * 52 + "\n")
    if open_browser and not os.environ.get("ADU_NO_BROWSER"):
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



class _DesktopBridge:
    """Python functions the page can call inside the desktop window (window.pywebview.api)."""

    def listen(self):
        # The native web view has no speech recognition, so the mic uses Python's.
        try:
            return {"text": listen_once()}
        except Exception as e:
            return {"error": str(e)}


def run_desktop():
    """The desktop app: ADU's chat UI in its own native window (no browser needed).
    The server keeps running inside the app, so your phone can connect while it's open."""
    try:
        import webview
    except ImportError:
        print("[ADU] pywebview isn't installed (pip install pywebview) - opening the classic window.")
        return run_classic_desktop()

    import time
    port = config.PORT
    if _adu_running(port):
        print(f"[ADU] Using the ADU already running on port {port}.")
    else:
        if not _port_free(port):
            raise SystemExit(f"Port {port} is in use by another program. Set ADU_PORT to another port.")
        _startup_notice()
        start_server_thread(port)
        for _ in range(50):
            if _adu_running(port):
                break
            time.sleep(0.1)
    print(f"[ADU] Phones on this Wi-Fi can connect to {_local_ip()}:{port}")
    webview.create_window(config.ASSISTANT_NAME, f"http://localhost:{port}/", js_api=_DesktopBridge(),
                          width=1180, height=780, min_size=(420, 560), background_color="#0b0c10",
                          text_select=True)
    webview.start()


def run_classic_desktop():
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
    sub.add_parser("desktop", help="desktop app: chat UI in a native window (needs pywebview)")
    sub.add_parser("classic", help="the older tkinter desktop window")
    ex = sub.add_parser("export-web", help="write the chat UI as a static page (for the phone app)")
    ex.add_argument("out", help="folder to write index.html into, e.g. mobile/www")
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
    mode = args.mode or ("datasets" if IN_NOTEBOOK and ON_KAGGLE else "help" if IN_NOTEBOOK
                         else "desktop" if getattr(sys, "frozen", False) else "web")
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
    elif mode == "classic":
        run_classic_desktop()
    elif mode == "export-web":
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, "index.html"), "w", encoding="utf-8") as f:
            f.write(HTML)
        print("Wrote", os.path.join(args.out, "index.html"))
    else:
        run_server()


if __name__ == "__main__":
    main()
