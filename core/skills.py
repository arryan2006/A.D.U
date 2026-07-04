"""All the things the assistant can actually DO. Each function returns a string to speak."""
import platform
import subprocess
import webbrowser
import datetime
import xml.etree.ElementTree as ET

import requests
import psutil

SYSTEM = platform.system()   # 'Windows' | 'Darwin' (mac) | 'Linux'


# ---------- Device app control ----------
def open_app(name):
    name = name.strip()
    if not name:
        return "Which app?"
    try:
        if SYSTEM == "Windows":
            subprocess.Popen(f'start "" "{name}"', shell=True)
        elif SYSTEM == "Darwin":
            subprocess.Popen(["open", "-a", name])
        else:  # Linux
            subprocess.Popen([name])
        return f"Opening {name}"
    except Exception:
        return f"Couldn't open {name}. Check the app name."


def close_app(name):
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


# ---------- Internet / info ----------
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
    city = (city or "").strip()
    try:
        r = requests.get(f"https://wttr.in/{city}?format=3", timeout=8)
        return r.text.strip()
    except Exception:
        return "Weather service is unavailable right now."


def news(n=3):
    try:
        r = requests.get(
            "https://news.google.com/rss?hl=en-IN&gl=IN&ceid=IN:en", timeout=8
        )
        root = ET.fromstring(r.content)
        heads = [it.find("title").text for it in root.findall(".//item")[:n]]
        return "Top headlines. " + ". ".join(heads)
    except Exception:
        return "Couldn't fetch the news right now."


# ---------- Utilities ----------
def get_time():
    return datetime.datetime.now().strftime("It's %I:%M %p")


def get_date():
    return datetime.datetime.now().strftime("Today is %A, %d %B %Y")
