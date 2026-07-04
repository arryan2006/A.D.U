# 🤖 ADU — Home Personal Assistant Agent

A voice-controlled assistant that runs on your computer. It listens, talks back,
fetches info from the internet, and opens/closes apps on your device.

## What it can do
- 🎙️ Take **voice commands** (and reply by voice)
- 🌐 **Fetch info**: web search, Wikipedia facts, weather, news headlines
- 💻 **Manage apps**: open and close programs on your machine
- 🕒 Tell time / date
- 🧠 Optional **agentic mode** — Claude decides which action to run from free speech

---

## Setup (5 steps)

**1. Install Python 3.9+** — check with `python --version`

**2. Install the mic library (PyAudio). This is the only tricky one:**
- **Windows:** `pip install pipwin` then `pipwin install pyaudio`
- **Mac:** `brew install portaudio` then `pip install pyaudio`
- **Linux:** `sudo apt install portaudio19-dev python3-pyaudio espeak`

**3. Install the rest:**
```
pip install -r requirements.txt
```

**4. Open `config.py`** and set `HOME_CITY` to your city.

**5. Run it:**
```
python main.py            # voice mode
python main.py --text     # type instead of speak (good for first test)
```

> 💡 Test with `--text` first. If that works, the logic is fine and any issue is
> just mic/audio setup.

---

## Try saying (or typing)
| Command | What happens |
|---|---|
| `open chrome` | launches Chrome |
| `close notepad` | closes Notepad |
| `weather in Mumbai` | current weather |
| `what is blockchain` | short Wikipedia answer |
| `search best laptops 2026` | opens a Google search |
| `news` | top headlines |
| `time` / `date` | tells time/date |
| `exit` | quits |

---

## Make it smarter (agentic mode) — optional
In `config.py` set `USE_LLM = True`, then add your key in the terminal:
```
# Windows
setx ANTHROPIC_API_KEY "sk-ant-..."
# Mac/Linux
export ANTHROPIC_API_KEY="sk-ant-..."
```
Now Claude itself picks the right tool — so loose phrasing like
*"yaar mujhe Delhi ka mausam batao aur chrome khol do"* still works.

---

## Honest limitations
- This controls a **computer** (Windows/Mac/Linux), not a phone. Controlling
  Android apps needs a different stack (e.g. Tasker/ADB) — can be added later.
- Google speech-to-text needs **internet**. For fully offline voice, swap in
  `vosk` inside `core/voice.py`.
- `open_app` uses the app's real executable/name (e.g. `chrome`, `notepad`,
  `spotify`). Add friendly nicknames in `core/skills.py` if you want.

## Project structure
```
jarvis-assistant/
├── main.py            # the loop (voice + text mode)
├── config.py          # all your settings
├── requirements.txt
└── core/
    ├── voice.py       # speech-to-text + text-to-speech
    ├── brain.py       # rule-based router + Claude agentic loop
    └── skills.py      # the actual actions
```
Add a new skill = write a function in `skills.py`, then wire one line in `brain.py`.
