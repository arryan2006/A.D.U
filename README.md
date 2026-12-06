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

## Apps: desktop and phone

ADU's brain runs on your computer. The **desktop app** is ADU in its own window. The
**phone app** is a remote for it: what you say on the phone runs on the computer.

### Desktop app (macOS)
The Mac app (`ADU.app`) only runs on a Mac; for Windows use ADU.exe below.
```bash
packaging/build_mac.sh            # builds dist/ADU.app   (add --install to copy it to /Applications)
```
Double-click `ADU.app`. Its database (`adu.db`) and `.env` key live in
`~/Library/Application Support/ADU` (the first build copies them from this folder).
Without building: `python adu.py desktop`.

### Desktop app (Windows)
Download **ADU.exe** from this repo's [Releases page](../../releases/tag/windows-latest) and
double-click it: one file, no install, no Python. If Windows says "Windows protected your PC",
click **More info -> Run anyway** (the app isn't code-signed). On first launch, sign in and choose
Online or Offline; to go online, paste a Groq or Gemini API key when ADU asks.

The .exe is built on a Windows machine by GitHub Actions (`.github/workflows/windows-exe.yml`)
every time the app changes. To build it yourself on Windows:
`py -m pip install -r requirements.txt pyinstaller` then
`py -m PyInstaller --noconfirm packaging\ADU-windows.spec` -> `dist\ADU.exe`.

### Phone app (iPhone + Android)
1. On the computer, open ADU and click **Connect phone** (sidebar). It shows the computer's address.
2. In the phone app, enter that address with your name and phone number. Phone and computer
   must be on the same Wi-Fi.

No app installed? Scan the QR code in **Connect phone** with the phone's camera: ADU opens in the
browser, and **Add to Home Screen** keeps it like an app.

Build the phone apps (needs Node; Android Studio for Android, Xcode for iPhone):
```bash
cd mobile
npm install
npm run sync                      # copies the chat UI from adu.py into the apps
npx cap open android              # Android Studio -> Run, or: cd android && ./gradlew assembleDebug
npx cap open ios                  # Xcode -> pick your Team under Signing -> Run on your iPhone
```
The Android build is `mobile/android/app/build/outputs/apk/debug/app-debug.apk`; copy it to the
phone and open it to install (allow "install unknown apps" when asked).

### Accounts, private history, Online / Offline
- **Sign in with name + phone number.** A new number creates an account; a known number signs
  in only with the same name. Users, sessions and chats are stored in `adu.db` (SQLite) on the
  computer running ADU, and every chat belongs to one user: nobody else can list, open, continue
  or delete it.
- **Online or Offline, per user.** After the first sign-in each person chooses *Connect to the
  internet* (Groq/Gemini answers) or *Run the offline assistant* (only the trained model and
  keyword rules, no AI service). Switch any time with the Online/Offline button in the sidebar.
  If the internet drops while Online, ADU falls back to the offline brain.
- Chats saved before accounts existed move into the first account signed in **on the computer
  itself** (never a phone).
- No password or SMS code is used: anyone who knows a person's name and number, and is on the
  same Wi-Fi, can sign in as them. Only run ADU on a network you trust.

---

## Honest limitations
- ADU controls a **computer** (Windows/Mac/Linux). The phone app sends commands to that
  computer; it can't open apps on the phone itself.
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
