"""Servo calibration in your browser. No language model involved.

    pip install paho-mqtt
    python tools\\calibrate_ui.py

Opens http://localhost:8765. The page talks to this little program, which talks to the robot over MQTT with its
built-in servo commands (each move is slow, at most 15 degrees, one servo at a time). The robot's app must be
running and SERVO_TEST must be on in main.py. "Write into sketch.ino" edits the calibration constants for you.

Options:  --port 8765   --sketch path\\to\\sketch.ino  (default: the one in this repo)
"""
import argparse
import json
import re
import sys
import threading
import time
import types
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import paho.mqtt.client as mqtt

try:
    import msvcrt  # noqa: F401
except ImportError:                                            # calibrate.py needs it only for its keyboard tool
    sys.modules["msvcrt"] = types.ModuleType("msvcrt")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import calibrate  # noqa: E402  (reuses the constants and sketch-patching code)

HOST, BASE = "test.mosquitto.org", "ME193/q/jude"
# Nothing else can be sent from the page: servo moves, stop, the gait test commands and move previews.
ALLOWED = re.compile(
    r"^(servo (off|where|[0-3] [+-]?\d{1,3})|stop"
    r"|gait (get|settle \d{1,3}|set (fwd|back|left|right)( -?\d{1,2}){4}|run (fwd|back|left|right) [1-5]( [1-3])?)"
    r"|move (list|preview \d\|[01]\|[0-9:;,\- ]{1,900}))$")
TUNING_PATH = Path(__file__).resolve().parent.parent / "app" / "me193-walker" / "python" / "tuning.json"
KINDS = ("fwd", "back", "left", "right")


def clean_tuning(d):
    """Check and normalise the data saved to tuning.json. Raises ValueError if anything is out of range."""
    def num(v, lo, hi, what):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            raise ValueError(f"{what} must be a number from {lo} to {hi}")
        return int(round(v))
    out = {"speed": num(d.get("speed", 1), 1, 3, "speed"), "settle_ms": num(d.get("settle_ms", 80), 0, 500, "settle"),
           "gait": {}, "moves": {}}
    for k in KINDS:
        g = d.get("gait", {}).get(k, {})
        out["gait"][k] = {"reach": num(g.get("reach", 30), 0, 45, k + " reach"), "push": num(g.get("push", 8), -10, 25, k + " push"),
                          "trim_l": num(g.get("trim_l", 0), -15, 15, k + " trim"), "trim_r": num(g.get("trim_r", 0), -15, 15, k + " trim")}
    for name, m in d.get("moves", {}).items():
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,15}", name):
            raise ValueError(f"move name '{name}': use lowercase letters, digits and _ (max 16)")
        keys = m.get("keys", [])
        if not 1 <= len(keys) <= 24:
            raise ValueError(f"move '{name}' needs 1 to 24 keyframes")
        out["moves"][name] = {
            "repeat": num(m.get("repeat", 1), 1, 5, "repeat"), "rest": bool(m.get("rest", True)),
            "keys": [{"ms": num(k.get("ms", 600), 50, 5000, "keyframe time"),
                      "a": [None if a is None else num(a, 30, 150, "angle") for a in (list(k.get("a", [])) + [None] * 4)[:4]]}
                     for k in keys]}
    return out

DRY_RUN = False                                # set by --dry-run
replies, got, lock = [], threading.Event(), threading.Lock()
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)


def on_message(c, u, msg):
    replies.append(msg.payload.decode(errors="replace"))
    got.set()


def robot(command, wait=8.0):
    """Send one command, return the robot's reply text or None."""
    if DRY_RUN:                                # testing the page itself: nothing is sent to the robot
        return "(dry run: not sent to the robot)"
    with lock:
        replies.clear()
        got.clear()
        client.publish(f"{BASE}/cmd", command)
        if not got.wait(wait):
            return None
        time.sleep(0.05)
        return replies[-1]


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Servo Calibration</title>
<style>
:root{--bg:#fafafa;--card:#fff;--fg:#1d2330;--mut:#6b7280;--line:#dde1e8;--acc:#2563eb;--ok:#15803d;--bad:#dc2626}
@media(prefers-color-scheme:dark){:root{--bg:#14161c;--card:#1d2029;--fg:#ececec;--mut:#9aa1b0;--line:#2f3442;--acc:#58c4dd;--ok:#83c167;--bad:#fc6255}}
*{box-sizing:border-box}body{margin:0;padding:16px;background:var(--bg);color:var(--fg);font:15px/1.45 system-ui,sans-serif}
h1{font-size:1.3rem;margin:0}h2{font-size:1rem;margin:0 0 6px}.mut{color:var(--mut)}
.top{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
.pill{padding:2px 10px;border-radius:99px;border:1px solid var(--line);font-size:.85rem}
.pill.ok{color:var(--ok);border-color:var(--ok)}.pill.bad{color:var(--bad);border-color:var(--bad)}
.steps{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin-bottom:12px;max-width:1100px}
.steps ol{margin:4px 0 0 18px;padding:0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(250px,1fr));gap:12px;max-width:1100px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px}
.angle{font-size:2.2rem;font-weight:700;font-variant-numeric:tabular-nums}
.bar{height:8px;border-radius:4px;background:var(--bg);border:1px solid var(--line);margin:4px 0 8px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--acc)}
button{font:inherit;color:var(--fg);background:var(--card);border:1px solid var(--line);border-radius:8px;padding:6px 10px;cursor:pointer;margin:2px}
button:hover:not(:disabled){border-color:var(--acc)}button:disabled{opacity:.4;cursor:default}
button.mark{border-color:var(--ok)}button.stop{background:var(--bad);border-color:var(--bad);color:#fff;font-weight:700;padding:10px 22px}
input[type=number]{font:inherit;width:70px;padding:5px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
.row{margin:6px 0}.chip{display:inline-block;padding:1px 8px;margin:2px;border-radius:10px;border:1px solid var(--ok);color:var(--ok);font-size:.85rem}
.limp{padding:8px;border:1px dashed var(--line);border-radius:8px;margin:6px 0}
pre{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px;overflow:auto;font-size:.82rem;margin:6px 0}
#msg{min-height:1.4em;margin:8px 0;font-weight:600;position:sticky;top:0;z-index:10;background:var(--bg);padding:8px 10px;border:1px solid var(--line);border-radius:8px;max-width:1100px}
.wide{max-width:1100px;margin-top:12px}
table{border-collapse:collapse;width:100%}th,td{padding:4px 6px;border-bottom:1px solid var(--line);text-align:left;font-size:.9rem}
th{color:var(--mut);font-weight:600}input.n{width:68px}input.t{width:160px;font:inherit;padding:5px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
select{font:inherit;padding:5px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--fg)}
.sm{padding:2px 7px;font-size:.85rem}
</style></head><body>
<div class="top"><h1>Servo calibration</h1><span id="conn" class="pill">checking the robot...</span>
  <button id="check">Check robot</button><button class="stop" id="stop">STOP</button><button id="off">All servos limp</button></div>

<div class="steps"><b>How to use this</b> (legs off the ground, hand near the servo battery)
<ol><li>For each servo: move its linkage by hand to a <b>safe middle spot</b>, type the angle you think it is at, press <b>Start holding</b>.</li>
<li>Use the small buttons to move it a little at a time. Watch the mechanism, and stop before it strains or hits a stop.</li>
<li>When it is in an important position, press a <b>Mark</b> button. Mark MIN and MAX for every servo (the safe range).</li>
<li>When the list at the bottom is complete, press <b>Write into sketch.ino</b>, then push the app and restart it.</li></ol></div>

<div id="msg" class="mut"></div>
<div class="grid" id="cards"></div>

<div class="card wide"><h2>What will be written into sketch.ino</h2><div id="missing" class="mut"></div><pre id="consts">nothing yet</pre>
  <button id="write" disabled>Write into sketch.ino</button> <button id="clear">Clear all marks</button></div>

<div class="card wide" id="gaitcard"><h2>2. Walking gait</h2>
  <p class="mut">Do part 1 first (positions). Then tune each move here with the legs <b>off the ground</b>, and again on the ground.
  <b>Reach</b> = how far a leg swings forward of centre. <b>Push back</b> = how far past centre it pushes while planted
  (small stops the robot tipping onto its face). <b>Trim L / R</b> = extra reach for one side to steer: drifting left? raise trim L (or lower trim R).
  Press <b>Test</b> to apply the numbers and run that many steps. Turns use the same numbers: turning left swings the legs the opposite way.</p>
  <div class="row">Speed <select id="speed"><option>1</option><option>2</option><option>3</option></select>
    &nbsp; Pause after planting (ms) <input type="number" class="n" id="settle" min="0" max="500">
    &nbsp; <button id="gload">Load from robot</button></div>
  <div id="gtable"></div>
  <div class="row"><button id="gsave">Save everything to tuning.json</button>
    <span class="mut">then push the app and restart so the robot starts with these numbers</span></div>
</div>

<div class="card wide" id="movecard"><h2>3. Moves: wave, dance, funny things</h2>
  <p class="mut">A move is a list of poses (keyframes). Each keyframe says "get all four servos to these angles in this many milliseconds".
  Leave an angle empty to leave that servo alone. Build one like this: pose the robot with the servo cards above (or type angles),
  press <b>Add keyframe from the servo cards</b>, repeat, then <b>Preview</b>. Moves never go faster than the servos safely can,
  and always stay inside each servo's limits. Use <b>Go to pose</b> on a row to try one pose by itself.</p>
  <div id="mbox"></div>
</div>

<script>
const NAMES=["Swing left","Lift left","Lift right","Swing right"];
const LIFTM=[["up","Mark UP (legs raised = rest)"],["down","Mark DOWN (legs planted)"]];
const SWINGM=[["center","Mark CENTER"],["forward","Mark FORWARD (how far to swing)"]];
const MARKS=[SWINGM,LIFTM,LIFTM,SWINGM];
const $=id=>document.getElementById(id);
let angles=[null,null,null,null], marks=JSON.parse(localStorage.getItem("marks")||"{}"), busy=false;
for(let i=0;i<4;i++) marks[i]=marks[i]||{};
const say=(t,bad)=>{$("msg").textContent=t;$("msg").style.color=bad?"var(--bad)":"var(--fg)";};

async function api(path,body){
  const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body||{})});
  return r.json();
}
async function send(cmd){
  if(busy) return null; busy=true; render();
  try{
    const r=await api("/api/send",{cmd});
    if(r.reply==null){ conn(false); say("No answer from the robot (is the app running and the board online?).",true); return null; }
    conn(true); say(r.reply); return r.reply;
  }finally{ busy=false; render(); }
}
function conn(ok){ $("conn").className="pill "+(ok?"ok":"bad"); $("conn").textContent=ok?"robot answered":"no answer from the robot"; }
function parseAngle(reply){ const m=reply.match(/at (\d+) degrees/)||reply.match(/holding at (\d+)/); return m?parseInt(m[1]):null; }

async function check(){
  const r=await send("servo where"); if(r==null) return;
  const part=r.split("):").pop(); const vals=part.split(",").map(s=>s.trim());
  angles=[0,1,2,3].map(i=>/^\d+$/.test(vals[i]||"")?parseInt(vals[i]):null); render();
}
async function start(i){ const v=parseInt($("start"+i).value); if(isNaN(v)) return; const r=await send(`servo ${i} ${v}`); if(r){ const a=parseAngle(r); if(a!=null) angles[i]=a; render(); } }
async function nudge(i,d){ const r=await send(`servo ${i} ${d>0?"+":"-"}${Math.abs(d)}`); if(r){ const a=parseAngle(r); if(a!=null) angles[i]=a; render(); } }
function mark(i,key){ if(angles[i]==null) return; marks[i][key]=angles[i]; localStorage.setItem("marks",JSON.stringify(marks)); render(); refresh(); }
function unmark(i,key){ delete marks[i][key]; localStorage.setItem("marks",JSON.stringify(marks)); render(); refresh(); }

async function refresh(){
  const r=await api("/api/constants",{marks});
  $("consts").textContent=r.lines.length?r.lines.join("\n"):"nothing complete yet";
  $("missing").textContent=r.missing.length?"Still to mark: "+r.missing.join("; "):"Everything is marked.";
  $("write").disabled=!r.lines.length;
}
function render(){
  $("cards").innerHTML=[0,1,2,3].map(i=>{
    const a=angles[i], holding=a!=null, pct=holding?Math.round((a-30)/120*100):0;
    const nudges=[-10,-5,-2,-1,1,2,5,10].map(d=>`<button ${busy?"disabled":""} onclick="nudge(${i},${d})">${d>0?"+":""}${d}</button>`).join("");
    const marksBtns=MARKS[i].concat([["min","Mark MIN (safe limit)"],["max","Mark MAX (safe limit)"]])
      .map(([k,l])=>`<button class="mark" ${holding&&!busy?"":"disabled"} onclick="mark(${i},'${k}')">${l}</button>`).join("");
    const chips=Object.entries(marks[i]).map(([k,v])=>`<span class="chip" title="click to remove" style="cursor:pointer" onclick="unmark(${i},'${k}')">${k} = ${v}</span>`).join("")||'<span class="mut">nothing marked</span>';
    return `<div class="card"><h2>Servo ${i}: ${NAMES[i]}</h2>
      <div class="angle">${holding?a+"&deg;":"limp"}</div><div class="bar"><i style="width:${pct}%"></i></div>
      ${holding?`<div class="row">Move by degrees:<br>${nudges}</div>`:
        `<div class="limp">Not holding. Move the linkage by hand to a SAFE spot, then type the angle it is at:<br>
         <input type="number" id="start${i}" value="90" min="30" max="150"> <button ${busy?"disabled":""} onclick="start(${i})">Start holding</button></div>`}
      <div class="row">${marksBtns}</div><div class="row">${chips}</div></div>`;
  }).join("");
}
$("check").onclick=check;
$("stop").onclick=async()=>{ say("Stopping..."); await fetch("/api/send",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({cmd:"stop"})}).then(r=>r.json()).then(r=>say(r.reply||"stop sent (no reply)")); };
$("off").onclick=async()=>{ const r=await send("servo off"); if(r){ angles=[null,null,null,null]; render(); } };
$("clear").onclick=()=>{ if(confirm("Forget all marks?")){ marks={0:{},1:{},2:{},3:{}}; localStorage.setItem("marks",JSON.stringify(marks)); render(); refresh(); } };
$("write").onclick=async()=>{ if(!confirm("Write these numbers into sketch.ino?")) return;
  const r=await api("/api/write",{marks}); say(r.ok?"Written: "+r.written.join(", ")+". Now push the app and restart it so the sketch rebuilds.":(r.error||"failed"),!r.ok); };
/* ---------------------------- gait tuning and moves ---------------------------- */
const KINDS=[["fwd","Forward"],["back","Backward"],["left","Turn left"],["right","Turn right"]];
const clone=o=>JSON.parse(JSON.stringify(o));
let tuning={speed:1,settle_ms:80,gait:{},moves:{}}, draft=null, curMove=null;

async function loadTuning(){
  tuning=await fetch("/api/tuning").then(r=>r.json());
  const names=Object.keys(tuning.moves);
  if(curMove===null && names.length) curMove=names[0];
  draft=curMove&&tuning.moves[curMove]?{name:curMove,...clone(tuning.moves[curMove])}:newDraft();
  $("speed").value=tuning.speed; $("settle").value=tuning.settle_ms; renderTuning();
}
const newDraft=()=>({name:"",repeat:1,rest:true,keys:[]});
async function saveAll(){
  tuning.speed=parseInt($("speed").value)||1; tuning.settle_ms=parseInt($("settle").value)||0;
  const r=await api("/api/tuning/save",tuning);
  say(r.ok?"Saved to tuning.json. Now push the app and restart it so the robot uses these numbers.":"Not saved: "+r.error,!r.ok);
  return r.ok;
}
function setG(k,f,v){ tuning.gait[k][f]=parseInt(v)||0; }
async function applyG(k){
  const g=tuning.gait[k];
  const s=parseInt($("settle").value); if(!isNaN(s)) await send("gait settle "+Math.max(0,Math.min(500,s)));
  return send(`gait set ${k} ${g.reach} ${g.push} ${g.trim_l} ${g.trim_r}`);
}
async function testG(k,n){ const a=await applyG(k); if(a==null) return; await send(`gait run ${k} ${n} ${$("speed").value}`); }
$("gload").onclick=async()=>{
  const r=await send("gait get"); if(!r) return;
  const m=r.match(/\): ([-\d,;]+)\|(\d+)/); if(!m) return;
  m[1].split(";").forEach((s,i)=>{ const [re,pu,tl,tr]=s.split(",").map(Number); tuning.gait[KINDS[i][0]]={reach:re,push:pu,trim_l:tl,trim_r:tr}; });
  $("settle").value=m[2]; renderTuning();
};
$("gsave").onclick=saveAll;

function renderTuning(){
  const dis=busy?"disabled":"";
  $("gtable").innerHTML=`<table><tr><th></th><th>Reach</th><th>Push back</th><th>Trim L</th><th>Trim R</th><th>Try it</th></tr>`+
    KINDS.map(([k,label])=>{ const g=tuning.gait[k]||{reach:30,push:8,trim_l:0,trim_r:0}; tuning.gait[k]=g;
      return `<tr><td><b>${label}</b></td>`+["reach","push","trim_l","trim_r"].map(f=>
        `<td><input class="n" type="number" value="${g[f]}" oninput="setG('${k}','${f}',this.value)"></td>`).join("")+
        `<td><button class="sm" ${dis} onclick="applyG('${k}')">Apply</button>`+
        [1,3,5].map(n=>`<button class="sm" ${dis} onclick="testG('${k}',${n})">Test ${n}</button>`).join("")+`</td></tr>`;}).join("")+`</table>`;

  const names=Object.keys(tuning.moves), d=draft;
  const opts=names.map(n=>`<option value="${n}" ${n===curMove?"selected":""}>${n}</option>`).join("")+`<option value="" ${curMove?"":"selected"}>(new move)</option>`;
  const hdr=["Swing L","Lift L","Lift R","Swing R"];
  const rows=d.keys.map((kf,i)=>`<tr><td>${i+1}</td>`+kf.a.map((a,j)=>
      `<td><input class="n" type="number" min="30" max="150" placeholder="keep" value="${a==null?"":a}" oninput="setA(${i},${j},this.value)"></td>`).join("")+
      `<td><input class="n" type="number" min="50" max="5000" value="${kf.ms}" oninput="draft.keys[${i}].ms=parseInt(this.value)||600"></td>`+
      `<td><button class="sm" ${dis} onclick="goKey(${i})">Go to pose</button> <button class="sm" onclick="capKey(${i})">Capture</button> `+
      `<button class="sm" onclick="moveKey(${i},-1)">&uarr;</button><button class="sm" onclick="moveKey(${i},1)">&darr;</button>`+
      `<button class="sm" onclick="delKey(${i})">&times;</button></td></tr>`).join("");
  $("mbox").innerHTML=`<div class="row">Move: <select id="msel" onchange="pickMove(this.value)">${opts}</select>
      Name <input class="t" id="mname" value="${d.name}" placeholder="wave" oninput="draft.name=this.value.toLowerCase()">
      Repeat <input class="n" type="number" min="1" max="5" value="${d.repeat}" oninput="draft.repeat=parseInt(this.value)||1">
      <label><input type="checkbox" ${d.rest?"checked":""} onchange="draft.rest=this.checked"> go back to rest at the end</label></div>
    <table><tr><th>#</th>${hdr.map(h=>`<th>${h}</th>`).join("")}<th>Time (ms)</th><th></th></tr>${rows||'<tr><td colspan="7" class="mut">No keyframes yet.</td></tr>'}</table>
    <div class="row"><button ${dis} onclick="addKey()">Add keyframe from the servo cards</button><button onclick="blankKey()">Add blank keyframe</button>
      <button ${dis} onclick="previewMove()">Preview move</button><button class="stop" style="padding:6px 14px" onclick="stopMove()">STOP</button>
      <button onclick="saveMove()">Save move</button><button ${curMove?"":"disabled"} onclick="deleteMove()">Delete this move</button></div>`;
}
function setA(i,j,v){ const n=parseInt(v); draft.keys[i].a[j]=isNaN(n)?null:Math.max(30,Math.min(150,n)); }
function pickMove(n){ curMove=n||null; draft=n&&tuning.moves[n]?{name:n,...clone(tuning.moves[n])}:newDraft(); renderTuning(); }
function addKey(){ draft.keys.push({ms:600,a:[0,1,2,3].map(j=>angles[j])}); renderTuning(); }
function blankKey(){ draft.keys.push({ms:600,a:[null,null,null,null]}); renderTuning(); }
function capKey(i){ [0,1,2,3].forEach(j=>{ if(angles[j]!=null) draft.keys[i].a[j]=angles[j]; }); renderTuning(); }
function delKey(i){ draft.keys.splice(i,1); renderTuning(); }
function moveKey(i,d){ const j=i+d; if(j<0||j>=draft.keys.length) return; [draft.keys[i],draft.keys[j]]=[draft.keys[j],draft.keys[i]]; renderTuning(); }
const specOf=(rep,rest,keys)=>`${rep}|${rest?1:0}|`+keys.map(k=>`${k.ms}:${k.a.map(x=>x==null?"-":x).join(",")}`).join(";");
async function goKey(i){ const k=draft.keys[i]; const r=await send("move preview "+specOf(1,false,[k])); if(r!=null) await check(); }
async function previewMove(){
  if(!draft.keys.length){ say("Add at least one keyframe first.",true); return; }
  const r=await send("move preview "+specOf(draft.repeat,draft.rest,draft.keys)); if(r!=null) await check();
}
async function stopMove(){ const r=await fetch("/api/send",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({cmd:"stop"})}).then(r=>r.json()); say(r.reply||"stop sent"); }
async function saveMove(){
  const n=(draft.name||"").trim();
  if(!/^[a-z][a-z0-9_]{0,15}$/.test(n)){ say("Give the move a name: lowercase letters, digits or _ (up to 16), starting with a letter.",true); return; }
  if(!draft.keys.length){ say("Add at least one keyframe first.",true); return; }
  if(curMove && curMove!==n) delete tuning.moves[curMove];
  tuning.moves[n]={repeat:draft.repeat,rest:draft.rest,keys:clone(draft.keys)}; curMove=n;
  if(await saveAll()) renderTuning();
}
async function deleteMove(){ if(!curMove||!confirm(`Delete the move '${curMove}'?`)) return; delete tuning.moves[curMove]; curMove=null; draft=newDraft(); await saveAll(); renderTuning(); }

/* the existing busy flag also disables the new buttons */
const _render=render; render=function(){ _render(); if(draft) renderTuning(); };
render(); refresh(); check(); loadTuning();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    sketch = calibrate.SKETCH

    def log_message(self, *args):           # quiet
        pass

    def reply(self, obj, code=200, ctype="application/json"):
        body = (obj if isinstance(obj, str) else json.dumps(obj)).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    tuning = TUNING_PATH

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self.reply(PAGE, ctype="text/html")
        elif self.path == "/api/tuning":
            try:
                self.reply(clean_tuning(json.loads(Handler.tuning.read_text())))
            except Exception:                       # no file yet: the defaults
                self.reply(clean_tuning({}))
        else:
            self.reply({"error": "not found"}, 404)

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
        if self.path == "/api/send":
            cmd = str(data.get("cmd", "")).strip().lower()
            if not ALLOWED.match(cmd):
                return self.reply({"reply": "That command is not allowed from this page."})
            if cmd == "stop":                      # never wait behind a running test: the robot handles stop at once
                if not DRY_RUN:
                    client.publish(f"{BASE}/cmd", "stop")
                return self.reply({"reply": "Stop sent."})
            slow = cmd.startswith(("gait run", "move preview"))   # a test walk or a move takes a while to finish
            return self.reply({"reply": robot(cmd, wait=75.0 if slow else 8.0)})
        if self.path == "/api/tuning/save":
            try:
                clean = clean_tuning(data)
            except (ValueError, AttributeError, TypeError) as exc:
                return self.reply({"ok": False, "error": str(exc)})
            Handler.tuning.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")
            return self.reply({"ok": True, "path": str(Handler.tuning)})
        marks = {int(k): v for k, v in data.get("marks", {}).items()}
        for i in range(4):
            marks.setdefault(i, {})
        if self.path == "/api/constants":
            consts = calibrate.constants(marks)
            need = []
            for i in (1, 2):                      # lift servos
                need += [f"servo {i} {k}" for k in ("up", "down") if k not in marks[i]]
            for i in (0, 3):                      # swing servos
                need += [f"servo {i} {k}" for k in ("center", "forward") if k not in marks[i]]
            need += [f"servo {i} {k}" for i in range(4) for k in ("min", "max") if k not in marks[i]]
            return self.reply({"lines": list(consts.values()), "missing": need})
        if self.path == "/api/write":
            consts = calibrate.constants(marks)
            if not consts:
                return self.reply({"ok": False, "error": "Nothing complete to write yet."})
            written = calibrate.patch_sketch(Handler.sketch, consts)
            return self.reply({"ok": bool(written), "written": written, "error": "No matching lines in the sketch."})
        self.reply({"error": "not found"}, 404)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--sketch", default=str(calibrate.SKETCH))
    ap.add_argument("--tuning", default=str(TUNING_PATH))
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="never talk to the robot (for testing the page itself)")
    args = ap.parse_args()
    global DRY_RUN
    DRY_RUN = args.dry_run
    Handler.sketch = Path(args.sketch)
    Handler.tuning = Path(args.tuning)
    client.on_message = on_message
    if not DRY_RUN:
        client.connect(HOST, 1883, keepalive=30)
        client.subscribe(BASE)
        client.loop_start()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://localhost:{args.port}"
    print(f"Calibration page: {url}   (Ctrl+C to quit)\nSketch that will be edited: {Handler.sketch}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        print("\nTurning servos off...")
        robot("servo off", wait=4)
        if not DRY_RUN:
            client.loop_stop()


if __name__ == "__main__":
    main()
