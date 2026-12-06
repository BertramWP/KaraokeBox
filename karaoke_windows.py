#!/usr/bin/env python3
"""Karaoke Box for Windows. No installs needed beyond Python 3.8+.
Run it, log in to Spotify once in the browser window it opens, play a song."""
import base64, hashlib, json, re, secrets, threading, time, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlencode, urlparse, parse_qs
from urllib.request import Request, urlopen
from urllib.error import HTTPError

PORT = 8080
BASE = Path(__file__).resolve().parent
CFG = json.loads((BASE / "config.json").read_text(encoding="utf-8"))
CLIENT_ID = CFG["spotify_client_id"].strip()
REDIRECT = f"http://127.0.0.1:{PORT}/callback"   # add this exact URI in your Spotify app
STATE_PATH = BASE / "state.json"

try: ST = json.loads(STATE_PATH.read_text())
except Exception: ST = {}
def save(): STATE_PATH.write_text(json.dumps(ST))

def http(url, data=None, headers=None, timeout=10):
    req = Request(url, data=urlencode(data).encode() if data else None, headers=headers or {})
    try:
        with urlopen(req, timeout=timeout) as r: return r.status, r.read(), r.headers
    except HTTPError as e: return e.code, e.read(), e.headers

# ---------- Spotify login (PKCE) ----------
PENDING = {}
def b64u(b): return base64.urlsafe_b64encode(b).decode().rstrip("=")
def login_url():
    verifier = b64u(secrets.token_bytes(48)); state = secrets.token_hex(8); PENDING[state] = verifier
    return "https://accounts.spotify.com/authorize?" + urlencode({
        "client_id": CLIENT_ID, "response_type": "code", "redirect_uri": REDIRECT,
        "scope": "user-read-currently-playing user-read-playback-state", "state": state,
        "code_challenge_method": "S256", "code_challenge": b64u(hashlib.sha256(verifier.encode()).digest())})
def token_call(data):
    code, body, _ = http("https://accounts.spotify.com/api/token", data=data)
    if code != 200: raise RuntimeError(f"Spotify said {code}: {body[:200].decode(errors='replace')}")
    j = json.loads(body); ST["access"] = j["access_token"]; ST["expires"] = time.time() + j["expires_in"] - 60
    if j.get("refresh_token"): ST["refresh"] = j["refresh_token"]
    save()
def access():
    if not ST.get("refresh"): return None
    if time.time() >= ST.get("expires", 0):
        token_call({"grant_type": "refresh_token", "refresh_token": ST["refresh"], "client_id": CLIENT_ID})
    return ST["access"]

# ---------- Lyrics (LRCLIB) ----------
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
        c, b, _ = http("https://lrclib.net/api/get?" + urlencode({"artist_name": artist, "track_name": title,
                       "album_name": tr["album"]["name"], "duration": dur}))
        if c == 200 and json.loads(b).get("syncedLyrics"): return parse_lrc(json.loads(b)["syncedLyrics"])
        c, b, _ = http("https://lrclib.net/api/search?" + urlencode({"track_name": title, "artist_name": artist}))
        if c == 200:
            cand = sorted([x for x in json.loads(b) if x.get("syncedLyrics")], key=lambda x: abs(x["duration"] - dur))
            if cand: return parse_lrc(cand[0]["syncedLyrics"])
    except Exception as e: print("lyrics:", e)
    return []

NOW = {"track": None, "lyrics": [], "lyr_state": "none", "playing": False, "progress": 0, "t": 0}
def load_lyrics(tr):
    NOW["lyr_state"] = "loading"; l = fetch_lyrics(tr)
    if NOW["track"] and NOW["track"]["id"] == tr["id"]:
        NOW["lyrics"] = l; NOW["lyr_state"] = "ok" if l else "none"

def poller():
    while True:
        time.sleep(2)
        try:
            tok = access()
            if not tok: continue
            t0 = time.time()
            code, body, hdr = http("https://api.spotify.com/v1/me/player/currently-playing", headers={"Authorization": "Bearer " + tok}, timeout=8)
            if code == 401: ST["expires"] = 0; continue
            if code == 429: time.sleep(int(hdr.get("Retry-After", 5))); continue
            j = json.loads(body) if code == 200 and body else None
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

# ---------- Tiny web server ----------
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send(self, code, body, ctype="text/html; charset=utf-8"):
        b = body if isinstance(body, bytes) else body.encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(b)
    def redirect(self, url):
        self.send_response(302); self.send_header("Location", url); self.send_header("Content-Length", "0"); self.end_headers()
    def do_GET(self): self.route()
    def do_POST(self): self.route()
    def route(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/":
            return self.send(200, (BASE / "display.html").read_bytes())
        if u.path == "/api/now":
            stage = "ready" if ST.get("refresh") else "spotify"
            steps = [] if stage == "ready" else [{"title": "Connect your Spotify", "qr": "", "url": "/login",
                     "text": "Log in once. It's remembered next time."}]
            pos = NOW["progress"] + ((time.time() - NOW["t"]) * 1000 if NOW["playing"] else 0)
            return self.send(200, json.dumps({"stage": stage, "steps": steps, "track": NOW["track"], "lyrics": NOW["lyrics"],
                "lyr_state": NOW["lyr_state"], "playing": NOW["playing"], "pos_ms": pos, "offset_ms": ST.get("offset", 0), "remote_qr": ""}),
                "application/json")
        if u.path == "/login": return self.redirect(login_url())
        if u.path == "/callback":
            try:
                if "error" in q: raise RuntimeError(q["error"][0])
                verifier = PENDING.pop(q["state"][0])
                token_call({"grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": REDIRECT,
                            "client_id": CLIENT_ID, "code_verifier": verifier})
                return self.redirect("/")
            except Exception as e:
                return self.send(400, f"<body style='font-family:sans-serif;background:#0b0b12;color:#fff;padding:40px'><h1>Couldn't connect</h1><p>{e}</p><p><a style='color:#ffd23f' href='/'>Back</a></p>")
        if u.path == "/api/offset":
            ST["offset"] = 0 if q.get("reset") else ST.get("offset", 0) + int(q.get("d", ["0"])[0]); save()
            return self.send(200, "{}", "application/json")
        if u.path == "/api/forget":
            for k in ("access", "refresh", "expires"): ST.pop(k, None)
            save(); return self.send(200, "{}", "application/json")
        self.send(404, "Not found")

if __name__ == "__main__":
    threading.Thread(target=poller, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    print(f"Karaoke Box running at http://127.0.0.1:{PORT}/  (Ctrl+C to stop)")
    print(f"Spotify redirect URI to add in your app: {REDIRECT}")
    threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{PORT}/")).start()
    try: srv.serve_forever()
    except KeyboardInterrupt: pass
