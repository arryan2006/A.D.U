"""Microphone in (speech -> text) and speaker out (text -> speech)."""
import speech_recognition as sr
import pyttsx3
import config


class Voice:
    def __init__(self):
        self.recognizer = sr.Recognizer()
        self.tts = pyttsx3.init()
        self.tts.setProperty("rate", 175)   # speaking speed

    def speak(self, text):
        if not text:
            return
        print(f"🤖 {config.ASSISTANT_NAME}: {text}")
        self.tts.say(text)
        self.tts.runAndWait()

    def listen(self):
        """Returns lowercased text, or '' if nothing understood."""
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
            return ""                       # heard noise, no words
        except sr.RequestError:
            print("⚠️  Google speech service unreachable (needs internet).")
            return ""
