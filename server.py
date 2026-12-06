#!/usr/bin/env python3
"""Karaoke Box: phone-driven Wi-Fi + Spotify pairing, lyrics lookup, display API."""
import base64, io, json, os, secrets, subprocess, threading, time
from importlib import import_module
from pathlib import Path
from urllib.parse import urlencode
import requests
try:
    segno = import_module("segno")
except ImportError:
    segno = None
from flask import Flask, jsonify, request, redirect, Response, send_from_directory

BASE = Path(__file__).resolve().parent
CFG = json.loads((BASE / "config.json").read_text())
IFACE = CFG.get("wifi_iface", "wlan0")
STATE_PATH = Path(os.environ.get("KARAOKE_STATE", BASE / "state.json"))
HOTSPOT = "KaraokeSetup"
AP_IP = "10.42.0.1"
BOOT = time.time()

# ---------- persistent state (tokens, hotspot password, sync offset) ----------
def save_state():
    STATE_PATH.write_text(json.dumps(ST)); os.chmod(STATE_PATH, 0o600)
try: ST = json.loads(STATE_PATH.read_text())
except Exception: ST = {}
if "ap_pass" not in ST:
    ST.update(ap_pass=secrets.token_hex(4), ap_ssid="KaraokeBox-" + secrets.token_hex(2).upper(), offset=0)
    save_state()

# ---------- Wi-Fi via NetworkManager ----------
def sh(*a, timeout=40):
    try: return subprocess.run(a, capture_output=True, text=True, timeout=timeout)
    except Exception as e:
        return subprocess.CompletedProcess(a, 1, "", str(e))
def active_conn():
    c = sh("nmcli", "-g", "GENERAL.CONNECTION", "dev", "show", IFACE).stdout.strip()
    return "" if c in ("", "--") else c
def my_ip():
    o = sh("nmcli", "-g", "IP4.ADDRESS", "dev", "show", IFACE).stdout.strip().split("\n")[0]
    return o.split("/")[0] if o else ""
def hotspot_on(): return active_conn() == HOTSPOT
def online(): return bool(active_conn()) and not hotspot_on() and bool(my_ip())

NETS = []
def scan():
    global NETS
    out = sh("nmcli", "-t", "-f", "SSID,SIGNAL", "dev", "wifi", "list", "ifname", IFACE, "--rescan", "yes").stdout
    best = {}
    for line in out.splitlines():
        ssid, _, sig = line.rpartition(":")
        ssid = ssid.replace("\\:", ":")
        if ssid: best[ssid] = max(best.get(ssid, 0), int(sig or 0))
    NETS = [s for s, _ in sorted(best.items(), key=lambda x: -x[1])]
def start_hotspot():
    scan()
    sh("nmcli", "con", "delete", HOTSPOT)
    sh("nmcli", "dev", "wifi", "hotspot", "ifname", IFACE, "con-name", HOTSPOT,
       "ssid", ST["ap_ssid"], "password", ST["ap_pass"])

busy = False
def join_wifi(ssid, pw):
    global busy
    busy = True
    try:
        time.sleep(2)  # let the HTTP reply reach the phone first
        sh("nmcli", "con", "down", HOTSPOT)
        args = ["nmcli", "dev", "wifi", "connect", ssid, "ifname", IFACE] + (["password", pw] if pw else [])
        if sh(*args, timeout=60).returncode != 0: start_hotspot()
    finally: busy = False

def supervisor():
    last = 0
    while True:
        time.sleep(4)
        if busy or online() or hotspot_on(): continue
        if time.time() - BOOT < 30 or time.time() - last < 20: continue  # give saved Wi-Fi time to connect
        last = time.time(); start_hotspot()

# ---------- Spotify (PKCE, no client secret) ----------
PENDING = {}
def b64u(b): return base64.urlsafe_b64encode(b).decode().rstrip("=")
def login_url():
    import hashlib
    verifier = b64u(secrets.token_bytes(48)); nonce = secrets.token_hex(8)
    PENDING[nonce] = verifier
    q = urlencode({"client_id": CFG["spotify_client_id"], "response_type": "code",
        "redirect_uri": CFG["relay_url"], "scope": "user-read-currently-playing user-read-playback-state",
        "code_challenge_method": "S256", "code_challenge": b64u(hashlib.sha256(verifier.encode()).digest()),
        "state": b64u(f"http://{my_ip()}".encode()) + "." + nonce})
    return "https://accounts.spotify.com/authorize?" + q
def token_call(data):
    r = requests.post("https://accounts.spotify.com/api/token", data=data, timeout=15); r.raise_for_status()
    j = r.json(); ST["access"] = j["access_token"]; ST["expires"] = time.time() + j["expires_in"] - 60
    if j.get("refresh_token"): ST["refresh"] = j["refresh_token"]
    save_state()
def access():
    if not ST.get("refresh"): return None
    if time.time() >= ST.get("expires", 0):
        token_call({"grant_type": "refresh_token", "refresh_token": ST["refresh"], "client_id": CFG["spotify_client_id"]})
    return ST["access"]

# ---------- Lyrics (LRCLIB) ----------
import re
def parse_lrc(text):
    out = []
    for raw in text.split("\n"):
        m = re.match(r"^\s*((?:\[\d+:\d+(?:[.:]\d+)?\])+)\s*(.*)$", raw)
        if not m: continue
        for t in re.finditer(r"\[(\d+):(\d+)(?:[.:](\d+))?\]", m.group(1)):
            frac = int(t.group(3)) / 10 ** len(t.group(3)) if t.group(3) else 0
            out.append({"t": int((int(t.group(1)) * 60 + int(t.group(2)) + frac) * 1000), "text": m.group(2).strip()})
    return sorted(out, key=lambda x: x["t"])
def clean(s):
    s = re.sub(r"\s*[-–]\s*(remaster(ed)?|live|mono|stereo|single|radio edit|\d{4}).*$", "", s, flags=re.I)
    return re.sub(r"\s*\(.*?(remaster|live|version|edit).*?\)", "", s, flags=re.I).strip()
def fetch_lyrics(tr):
    artist, title, dur = tr["artists"][0]["name"], clean(tr["name"]), round(tr["duration_ms"] / 1000)
    try:
        r = requests.get("https://lrclib.net/api/get", timeout=10, params={"artist_name": artist,
            "track_name": title, "album_name": tr["album"]["name"], "duration": dur})
        if r.ok and r.json().get("syncedLyrics"): return parse_lrc(r.json()["syncedLyrics"])
        r = requests.get("https://lrclib.net/api/search", timeout=10, params={"track_name": title, "artist_name": artist})
        c = sorted([x for x in r.json() if x.get("syncedLyrics")], key=lambda x: abs(x["duration"] - dur)) if r.ok else []
        if c: return parse_lrc(c[0]["syncedLyrics"])
    except Exception as e: print("lyrics:", e)
    return []

# "polled" = the poller has completed at least one successful Spotify check since startup
NOW = {"track": None, "lyrics": [], "lyr_state": "none", "playing": False, "progress": 0, "t": 0, "polled": False}
def load_lyrics(tr):
    NOW["lyr_state"] = "loading"; l = fetch_lyrics(tr)
    if NOW["track"] and NOW["track"]["id"] == tr["id"]:
        NOW["lyrics"] = l; NOW["lyr_state"] = "ok" if l else "none"

def poller():
    first = True
    while True:
        if not first: time.sleep(2)   # check immediately on startup, then every 2 s
        first = False
        try:
            tok = access() if online() else None
            if not tok:
                time.sleep(1); first = True; continue   # not ready yet: retry quickly, then poll at once when it is
            t0 = time.time()
            r = requests.get("https://api.spotify.com/v1/me/player/currently-playing",
                             headers={"Authorization": "Bearer " + tok}, timeout=8)
            if r.status_code == 401: ST["expires"] = 0; continue
            if r.status_code == 429: time.sleep(int(r.headers.get("Retry-After", 5))); continue
            NOW["polled"] = True
            j = r.json() if r.status_code == 200 else None
            if not j or not j.get("item") or j.get("currently_playing_type") != "track":
                NOW.update(track=None, lyrics=[], playing=False, lyr_state="none"); continue
            it = j["item"]
            NOW.update(playing=j["is_playing"], progress=j["progress_ms"] + (time.time() - t0) * 500, t=time.time())
            if not NOW["track"] or NOW["track"]["id"] != it["id"]:
                NOW["track"] = {"id": it["id"], "name": it["name"], "duration_ms": it["duration_ms"],
                    "artist": ", ".join(a["name"] for a in it["artists"]),
                    "art": (it["album"]["images"] or [{}])[0].get("url", "")}
                NOW["lyrics"] = []
                threading.Thread(target=load_lyrics, args=(it,), daemon=True).start()
        except Exception as e: print("poll:", e)

# ---------- Web ----------
app = Flask(__name__)
STYLE = """<meta name=viewport content="width=device-width,initial-scale=1"><style>
body{font-family:system-ui,sans-serif;background:#0b0b12;color:#fff;margin:0;padding:24px;max-width:480px;margin:auto}
h1{font-size:24px}input,select,button{width:100%;padding:14px;border-radius:12px;border:1px solid #333;background:#15151f;color:#fff;font-size:16px;margin:6px 0;box-sizing:border-box}
button{background:#ffd23f;color:#111;font-weight:700;border:0}button.g{background:#222;color:#fff}p{opacity:.7;line-height:1.5}
.row{display:flex;gap:8px}.row button{flex:1}</style>"""
LOCAL = ("127.0.0.1", "::1")

@app.get("/")
def index():
    if request.remote_addr in LOCAL: return send_from_directory(BASE / "display", "index.html")
    return redirect("/setup" if not online() else "/remote")

@app.get("/qr.svg")
def qr():
    if segno is None:
        return Response("QR code support is unavailable; install the 'segno' package.", status=503, mimetype="text/plain")
    buf = io.BytesIO(); segno.make(request.args.get("d", "")[:300], error="m").save(buf, kind="svg", scale=10, border=2, dark="#000", light="#fff")
    return Response(buf.getvalue(), mimetype="image/svg+xml")

@app.get("/api/now")
def api_now():
    ip = my_ip()
    stage = "wifi" if not online() else ("spotify" if not ST.get("refresh") else "ready")
    steps = []
    if stage == "wifi" and hotspot_on():
        steps = [{"title": "1. Join the box's Wi-Fi", "text": ST["ap_ssid"], "qr": f"WIFI:T:WPA;S:{ST['ap_ssid']};P:{ST['ap_pass']};;"},
                 {"title": "2. Pick your home Wi-Fi", "text": "Opens by itself, or scan this", "qr": f"http://{AP_IP}/setup"}]
    elif stage == "spotify":
        steps = [{"title": "Connect your Spotify", "text": f"Phone on \"{active_conn()}\" Wi-Fi, then scan", "qr": f"http://{ip}/login"}]
    pos = NOW["progress"] + ((time.time() - NOW["t"]) * 1000 if NOW["playing"] else 0)
    return jsonify(stage=stage, steps=steps, track=NOW["track"], lyrics=NOW["lyrics"], lyr_state=NOW["lyr_state"],
                   playing=NOW["playing"], pos_ms=pos, offset_ms=ST.get("offset", 0), polled=NOW["polled"],
                   remote_qr=f"http://{ip}/remote")

@app.get("/setup")
def setup():
    opts = "".join(f"<option value='{n}'>" for n in NETS)
    return STYLE + f"""<h1>🎤 Karaoke Box</h1><p>Choose your home Wi-Fi so the box can reach Spotify.</p>
<input id=s list=n placeholder="Wi-Fi name" autocapitalize=off><datalist id=n>{opts}</datalist>
<input id=p type=password placeholder="Wi-Fi password"><button onclick=go()>Connect</button><p id=m></p>
<script>function go(){{fetch('/api/wifi',{{method:'POST',headers:{{'Content-Type':'application/json'}},
body:JSON.stringify({{ssid:s.value,password:p.value}})}});m.textContent='Joining… Switch your phone back to your home Wi-Fi, then scan the new code on the TV.'}}</script>"""

@app.post("/api/wifi")
def api_wifi():
    j = request.get_json(force=True)
    threading.Thread(target=join_wifi, args=(j.get("ssid", ""), j.get("password", "")), daemon=True).start()
    return jsonify(ok=True)

@app.get("/login")
def login():
    return redirect(login_url())

@app.get("/callback")
def callback():
    try:
        nonce = request.args["state"].split(".")[1]
        token_call({"grant_type": "authorization_code", "code": request.args["code"], "redirect_uri": CFG["relay_url"],
                    "client_id": CFG["spotify_client_id"], "code_verifier": PENDING.pop(nonce)})
        return STYLE + "<h1>✅ Connected</h1><p>Look at the TV, then play a song on Spotify.</p><a href=/remote style=color:#ffd23f>Open remote</a>"
    except Exception as e:
        return STYLE + f"<h1>Couldn't connect</h1><p>{e}</p><p>Scan the code on the TV again.</p>", 400

@app.get("/remote")
def remote():
    return STYLE + """<h1>🎤 Karaoke Box</h1><p id=t>…</p>
<p>Lyrics early or late? Nudge the timing:</p><div class=row><button onclick=o(-100)>− 0.1s</button><button onclick=o(100)>+ 0.1s</button></div>
<p id=o></p><button class=g onclick="o(0,1)">Reset timing</button>
<button class=g onclick="if(confirm('Disconnect Spotify?'))fetch('/api/forget',{method:'POST'}).then(()=>location.reload())">Disconnect Spotify</button>
<script>function o(d,r){fetch('/api/offset?d='+d+(r?'&reset=1':''),{method:'POST'}).then(()=>u())}
function u(){fetch('/api/now').then(r=>r.json()).then(j=>{t.textContent=j.track?('♪ '+j.track.name+' — '+j.track.artist):'Nothing playing';
o2.textContent='Timing: '+j.offset_ms+' ms'})}
var o2=document.getElementById('o');u();setInterval(u,3000)</script>"""

@app.post("/api/offset")
def api_offset():
    ST["offset"] = 0 if request.args.get("reset") else ST.get("offset", 0) + int(request.args.get("d", 0))
    save_state(); return jsonify(ok=True)

@app.post("/api/forget")
def api_forget():
    for k in ("access", "refresh", "expires"): ST.pop(k, None)
    save_state(); return jsonify(ok=True)

@app.errorhandler(404)
def captive(_):
    # Phones probe a known URL to detect captive portals; redirecting makes the setup page pop up.
    return redirect(f"http://{AP_IP}/setup") if hotspot_on() else ("Not found", 404)

if __name__ == "__main__":
    threading.Thread(target=supervisor, daemon=True).start()
    threading.Thread(target=poller, daemon=True).start()
    app.run(host="0.0.0.0", port=80, threaded=True)