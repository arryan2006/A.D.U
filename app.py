"""ADU — Humanized AI Interface.  Run: python app.py"""
import math
import threading
import tkinter as tk
import config
from core import brain
from core.voice import Voice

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
            if config.USE_LLM and bool(config.GEMINI_API_KEY):
                reply = brain.llm_agent(command)
            else:
                reply = brain.rule_based(command)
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


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    root = tk.Tk()
    root.lift()
    root.attributes("-topmost", True)
    root.after(200, lambda: root.attributes("-topmost", False))
    ADUApp(root)
    root.mainloop()

if __name__ == "__main__":
    main()