"""
Home Personal Assistant — entry point.

Run voice mode (default):   python main.py
Run text mode (no mic):     python main.py --text
"""
import sys
import config
from core import brain


EXIT_WORDS = {"exit", "quit", "stop", "goodbye", "bye", "shut down"}


def _llm_ready():
    return config.USE_LLM and bool(config.GEMINI_API_KEY)


def _startup_notice():
    if config.USE_LLM and not config.GEMINI_API_KEY:
        print("[!] USE_LLM is True but no GEMINI_API_KEY found.")
        print("    Running in BASIC mode (few commands only).")
        print("    Get a free key at aistudio.google.com, then set GEMINI_API_KEY.\n")


def handle(command):
    """Route one command to the right brain and return the reply text."""
    if _llm_ready():
        return brain.llm_agent(command)
    return brain.rule_based(command)


def run_text_mode():
    _startup_notice()
    print(f"{config.ASSISTANT_NAME} (text mode). Type 'exit' to quit.\n")
    while True:
        command = input("You: ").strip()
        if not command:
            continue
        if command.lower() in EXIT_WORDS:
            print(f"{config.ASSISTANT_NAME}: Goodbye!")
            break
        print(f"{config.ASSISTANT_NAME}: {handle(command)}\n")


def run_voice_mode():
    from core.voice import Voice
    _startup_notice()
    v = Voice()
    v.speak(f"{config.ASSISTANT_NAME} online. How can I help?")
    while True:
        command = v.listen()
        if not command:
            continue

        # Wake-word gate (skipped if WAKE_WORD is "")
        if config.WAKE_WORD:
            if config.WAKE_WORD not in command:
                continue
            command = command.replace(config.WAKE_WORD, "").strip()

        if command in EXIT_WORDS:
            v.speak("Goodbye!")
            break

        v.speak(handle(command))


if __name__ == "__main__":
    if "--text" in sys.argv:
        run_text_mode()
    else:
        try:
            run_voice_mode()
        except KeyboardInterrupt:
            print("\nBye!")
