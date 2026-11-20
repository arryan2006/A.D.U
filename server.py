"""ADU — Web Server.
Runs on your PC and serves the ADU UI to ANY device on the same WiFi.

  python server.py
  → opens in your desktop browser automatically
  → open the shown mobile URL on your phone
"""
import os
import socket
import threading
import webbrowser
import sys

# When packaged as .exe, make sure imports find bundled modules
if getattr(sys, 'frozen', False):
    os.chdir(os.path.dirname(sys.executable))

import config
from core import brain
from flask import Flask, request, jsonify

app = Flask(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Embedded mobile-first UI
# ─────────────────────────────────────────────────────────────────────────────
HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<title>ADU</title>
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
:root{
  --bg:#07080f;--surface:#0b0d18;--input-bg:#0f1623;--field-bg:#141e30;
  --blue:74,144,232;--violet:167,139,250;--green:74,222,128;--orange:255,100,60;
  --text-hi:#dde8ff;--text-mid:#3b5a8c;--text-hist:#1e3558;
}
html,body{height:100%;background:var(--bg);color:var(--text-hi);
  font-family:system-ui,-apple-system,"Segoe UI",sans-serif;
  -webkit-font-smoothing:antialiased;overflow:hidden}
body{display:flex;flex-direction:column;align-items:center;max-width:520px;margin:0 auto}

/* Header */
.hdr{width:100%;padding:env(safe-area-inset-top,16px) 24px 0;
     display:flex;justify-content:space-between;align-items:center;flex-shrink:0;
     padding-top:max(env(safe-area-inset-top),16px)}
.brand{font-size:10px;letter-spacing:5px;text-transform:uppercase;
       color:var(--text-mid);font-weight:600;user-select:none}
.hdr-right{display:flex;align-items:center;gap:14px}
.spk-btn{background:none;border:none;font-size:16px;cursor:pointer;
         color:var(--text-mid);padding:4px;transition:color .3s;line-height:1}
.spk-btn.on{color:rgb(var(--green))}
.status-dot{width:7px;height:7px;border-radius:50%;background:rgb(var(--blue));transition:background .8s}

/* Stage */
.stage{flex:1;display:flex;flex-direction:column;align-items:center;
       justify-content:center;width:100%;padding:0 28px;min-height:0}
.heard{font-size:13px;color:rgba(221,232,255,.28);font-style:italic;
       text-align:center;height:22px;line-height:22px;margin-bottom:16px;
       transition:opacity .6s;overflow:hidden;text-overflow:ellipsis;
       white-space:nowrap;max-width:100%}
canvas{display:block;touch-action:none}
.state-lbl{font-size:10px;letter-spacing:3px;text-transform:uppercase;
           color:var(--text-mid);margin-top:14px;height:14px;line-height:14px}
.response{margin-top:22px;font-size:clamp(15px,4vw,18px);line-height:1.72;
          color:var(--text-hi);text-align:center;max-width:400px;font-weight:350;
          min-height:72px;display:flex;align-items:center;justify-content:center}

/* Divider */
.div{width:100%;height:1px;
     background:linear-gradient(to right,transparent,#0f1e35 30%,#0f1e35 70%,transparent);
     flex-shrink:0;margin-top:auto}

/* History */
.history{width:100%;padding:8px 24px 4px;display:flex;flex-direction:column;
         gap:3px;overflow:hidden;max-height:72px;flex-shrink:0}
.h-row{display:flex;gap:8px;font-size:11px;white-space:nowrap;
       overflow:hidden;text-overflow:ellipsis;line-height:1.5;
       animation:faderow .35s forwards;opacity:0}
@keyframes faderow{from{opacity:0;transform:translateY(3px)}to{opacity:1;transform:none}}
.h-who{font-size:9px;letter-spacing:1.5px;text-transform:uppercase;
       font-weight:700;flex-shrink:0;padding-top:1px;color:#2a5080}
.h-txt{color:var(--text-hist);overflow:hidden;text-overflow:ellipsis}

/* Input bar */
.bar{width:100%;padding:10px 14px;padding-bottom:max(env(safe-area-inset-bottom,10px),10px);
     display:flex;gap:8px;background:var(--input-bg);border-top:1px solid #0c1522;
     flex-shrink:0}
.field-wrap{flex:1;background:var(--field-bg);border:1px solid #1e2f4a;
            border-radius:10px;display:flex;align-items:center;transition:border-color .2s}
.field-wrap:focus-within{border-color:#2a5a8c}
.field-input{flex:1;background:transparent;border:none;color:var(--text-hi);
             font-size:15px;font-family:inherit;padding:11px 14px;outline:none}
.field-input::placeholder{color:#1e3050}
.icon-btn{width:46px;height:46px;border:none;border-radius:10px;font-size:18px;
          cursor:pointer;display:flex;align-items:center;justify-content:center;
          transition:background .3s,transform .1s,opacity .2s;flex-shrink:0}
.icon-btn:active{transform:scale(.93)}
.icon-btn:disabled{opacity:.3;cursor:not-allowed}
.send-btn{background:rgb(var(--blue));color:#fff}
.mic-btn{background:var(--field-bg);color:var(--text-mid)}
.mic-btn.listening{background:rgb(var(--orange));color:#fff}
</style>
</head>
<body>

<div class="hdr">
  <span class="brand">A D U</span>
  <div class="hdr-right">
    <button class="spk-btn" id="spkBtn" title="Toggle voice replies" aria-label="Speaker">♪</button>
    <div class="status-dot" id="dot"></div>
  </div>
</div>

<div class="stage">
  <div class="heard" id="heard"></div>
  <canvas id="orb"></canvas>
  <div class="state-lbl" id="stateLbl"></div>
  <div class="response" id="resp">Hello! I'm ADU. How can I help?</div>
</div>

<div class="div"></div>
<div class="history" id="hist"></div>

<div class="bar">
  <div class="field-wrap">
    <input class="field-input" id="inp" type="text"
           placeholder="Say something…" autocomplete="off" autocorrect="off"
           spellcheck="false" enterkeyhint="send"/>
  </div>
  <button class="icon-btn mic-btn" id="micBtn" aria-label="Mic">🎤</button>
  <button class="icon-btn send-btn" id="sendBtn" aria-label="Send">
    <svg width="14" height="14" viewBox="0 0 14 14" fill="none">
      <path d="M1 7h12M8 2l5 5-5 5" stroke="white" stroke-width="1.8"
            stroke-linecap="round" stroke-linejoin="round"/>
    </svg>
  </button>
</div>

<script>
// ── Palette ──────────────────────────────────────────────────────────────────
const PAL = {
  idle:      [74,  144, 232],
  thinking:  [167, 139, 250],
  speaking:  [74,  222, 128],
  listening: [255, 100,  60],
};
const BG = '#07080f';

// ── State ─────────────────────────────────────────────────────────────────────
let appState  = 'idle';
let tick      = 0;
let curClr    = [...PAL.idle];
let tgtClr    = [...PAL.idle];
let speakerOn = false;

const dot      = document.getElementById('dot');
const stateLbl = document.getElementById('stateLbl');
const heardEl  = document.getElementById('heard');
const respEl   = document.getElementById('resp');
const histEl   = document.getElementById('hist');
const inp      = document.getElementById('inp');
const sendBtn  = document.getElementById('sendBtn');
const micBtn   = document.getElementById('micBtn');
const spkBtn   = document.getElementById('spkBtn');

function setState(s) {
  appState = s;
  tgtClr   = [...PAL[s]];
  dot.style.background = `rgb(${PAL[s].join(',')})`;
  const labels = {thinking:'thinking…', listening:'listening…'};
  stateLbl.textContent = labels[s] || '';
  micBtn.classList.toggle('listening', s === 'listening');
}

function setUIBusy(busy) {
  sendBtn.disabled = busy;
  micBtn.disabled  = busy;
  inp.disabled     = busy;
}

// ── Canvas orb ────────────────────────────────────────────────────────────────
const canvas = document.getElementById('orb');
const ctx    = canvas.getContext('2d');
const DPR    = Math.min(window.devicePixelRatio || 1, 2);
const SIZE   = Math.min(window.innerWidth * 0.42, 190);
canvas.width  = SIZE * DPR;
canvas.height = SIZE * DPR;
canvas.style.width  = SIZE + 'px';
canvas.style.height = SIZE + 'px';
ctx.scale(DPR, DPR);
const CX = SIZE/2, CY = SIZE/2, R = SIZE * 0.27;

function lerp(a,b,t){return a+(b-a)*t}
function lerpArr(a,b,t){return a.map((v,i)=>lerp(v,b[i],t))}
function hexBg(){return [7,8,15]}

function drawOrb() {
  const sp = appState==='thinking'?.038:appState==='listening'?.045:.015;
  tick += sp;
  curClr = lerpArr(curClr, tgtClr, 0.05);
  const [r,g,b] = curClr.map(Math.round);

  ctx.clearRect(0,0,SIZE,SIZE);

  // Bloom
  const bloom = ctx.createRadialGradient(CX,CY,R*.4,CX,CY,R*3.6);
  bloom.addColorStop(0,`rgba(${r},${g},${b},0.12)`);
  bloom.addColorStop(1,`rgba(${r},${g},${b},0)`);
  ctx.fillStyle=bloom; ctx.fillRect(0,0,SIZE,SIZE);

  // Rings
  for(let i=3;i>=1;i--){
    const phase=tick*1.6+i*1.4;
    const wave=Math.sin(phase)*.5+.5;
    const rr=R+i*R*.42+wave*i*R*.16;
    const alpha=.11*wave*(4-i)*(appState==='idle'?.6:1.2);
    ctx.strokeStyle=`rgba(${r},${g},${b},${Math.min(alpha,.3)})`;
    ctx.lineWidth=1.5;
    ctx.beginPath(); ctx.arc(CX,CY,rr,0,Math.PI*2); ctx.stroke();
  }

  // Sphere
  const bth=1+.05*Math.sin(tick*2.8);
  const cr=R*bth;
  const sph=ctx.createRadialGradient(CX-cr*.38,CY-cr*.4,cr*.06,CX,CY,cr);
  sph.addColorStop(0,'rgba(255,255,255,.92)');
  sph.addColorStop(.22,`rgb(${r},${g},${b})`);
  sph.addColorStop(.7, `rgb(${Math.max(0,r-35)},${Math.max(0,g-35)},${Math.max(0,b-35)})`);
  sph.addColorStop(1,  `rgb(${Math.max(0,r-65)},${Math.max(0,g-65)},${Math.max(0,b-65)})`);
  ctx.beginPath(); ctx.arc(CX,CY,cr,0,Math.PI*2);
  ctx.fillStyle=sph; ctx.fill();

  // Specular
  const spec=ctx.createRadialGradient(CX-cr*.28,CY-cr*.36,0,CX-cr*.15,CY-cr*.22,cr*.32);
  spec.addColorStop(0,'rgba(255,255,255,.48)');
  spec.addColorStop(1,'rgba(255,255,255,0)');
  ctx.beginPath(); ctx.arc(CX,CY,cr,0,Math.PI*2);
  ctx.fillStyle=spec; ctx.fill();

  requestAnimationFrame(drawOrb);
}
drawOrb();

// ── Text fade ────────────────────────────────────────────────────────────────
function fadeIn(el,text){
  el.animate([{opacity:0,transform:'translateY(5px)'},{opacity:1,transform:'none'}],
             {duration:380,fill:'forwards',easing:'ease-out'});
  el.textContent=text;
}

// ── History ───────────────────────────────────────────────────────────────────
function addHist(who,text){
  const short=text.length>56?text.slice(0,56)+'…':text;
  const row=document.createElement('div');
  row.className='h-row';
  row.innerHTML=`<span class="h-who">${who}</span><span class="h-txt">${short}</span>`;
  histEl.appendChild(row);
  while(histEl.children.length>5) histEl.removeChild(histEl.firstChild);
  histEl.scrollTop=histEl.scrollHeight;
}

// ── Speaker (Web Speech Synthesis) ───────────────────────────────────────────
spkBtn.addEventListener('click',()=>{
  speakerOn=!speakerOn;
  spkBtn.classList.toggle('on',speakerOn);
});

function speak(text){
  if(!speakerOn||!window.speechSynthesis) return;
  window.speechSynthesis.cancel();
  const u=new SpeechSynthesisUtterance(text);
  u.rate=1.0; u.pitch=1.0;
  window.speechSynthesis.speak(u);
}

// ── Chat (fetch backend) ──────────────────────────────────────────────────────
async function process(command){
  if(!command) return;
  heardEl.textContent=`"${command}"`;
  heardEl.style.opacity='1';
  addHist('You',command);
  setState('thinking');
  setUIBusy(true);

  try{
    const res=await fetch('/chat',{
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({command}),
    });
    const data=await res.json();
    const reply=data.reply||'Done.';
    setState('speaking');
    fadeIn(respEl,reply);
    addHist('ADU',reply);
    speak(reply);
    setTimeout(()=>{
      heardEl.style.opacity='0';
      setState('idle');
      setUIBusy(false);
      inp.focus();
    },2200);
  }catch(e){
    setState('idle');
    fadeIn(respEl,'Connection error — is the server running?');
    setUIBusy(false);
  }
}

// ── Text send ─────────────────────────────────────────────────────────────────
function send(){
  const text=inp.value.trim();
  if(!text||appState!=='idle') return;
  inp.value='';
  process(text);
}
sendBtn.addEventListener('click',send);
inp.addEventListener('keydown',e=>{ if(e.key==='Enter') send(); });

// ── Voice (Web Speech Recognition) ───────────────────────────────────────────
const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;

if(!SpeechRec){
  micBtn.title='Voice not supported in this browser. Use Chrome.';
  micBtn.style.opacity='.4';
}

micBtn.addEventListener('click',()=>{
  if(appState!=='idle'||!SpeechRec) return;
  setState('listening');
  setUIBusy(true);

  const rec=new SpeechRec();
  rec.lang='en-IN';
  rec.interimResults=false;
  rec.maxAlternatives=1;

  rec.onresult=(e)=>{
    const text=e.results[0][0].transcript;
    process(text);
  };
  rec.onerror=()=>{
    setState('idle');
    setUIBusy(false);
  };
  rec.onend=()=>{
    if(appState==='listening'){
      setState('idle');
      setUIBusy(false);
    }
  };
  rec.start();
});

inp.focus();

// ── Startup health check ──────────────────────────────────────────────────────
(async()=>{
  try{
    const r=await fetch('/health');
    const d=await r.json();
    if(!d.key_set){
      fadeIn(respEl,'No API key found. Add GROQ_API_KEY=gsk_... (or GEMINI_API_KEY) to the .env file, then restart the server.');
    }
  }catch(e){
    fadeIn(respEl,'Cannot reach server. Open Jarvis.bat on your PC first, then refresh this page.');
  }
})();
</script>
</body>
</html>"""


# ── Flask routes ──────────────────────────────────────────────────────────────

@app.route('/')
def index():
    return HTML, 200, {'Content-Type': 'text/html; charset=utf-8'}


@app.route('/health')
def health():
    return jsonify(ok=True, key_set=bool(config.LLM_KEY))


@app.route('/chat', methods=['POST'])
def chat():
    data    = request.get_json(silent=True) or {}
    command = (data.get('command') or '').strip()
    if not command:
        return jsonify(reply='')
    try:
        if config.USE_LLM and bool(config.LLM_KEY):
            reply = brain.llm_agent(command)
        else:
            reply = brain.rule_based(command)
    except Exception as e:
        reply = f"Something went wrong: {e}"
    return jsonify(reply=reply)


# ── Startup ───────────────────────────────────────────────────────────────────

def _local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return '127.0.0.1'


if __name__ == '__main__':
    ip   = _local_ip()
    # macOS AirPlay Receiver occupies port 5000, so default to 5050.
    port = int(os.environ.get('ADU_PORT', 5050))

    print("\n" + "="*46)
    print(f"  {config.ASSISTANT_NAME} is running!")
    print(f"  Desktop : http://localhost:{port}")
    print(f"  Mobile  : http://{ip}:{port}")
    print("  (both devices must be on the same WiFi)")
    print("="*46 + "\n")

    threading.Timer(1.2, lambda: webbrowser.open(f'http://localhost:{port}')).start()
    app.run(host='0.0.0.0', port=port, debug=False, use_reloader=False)