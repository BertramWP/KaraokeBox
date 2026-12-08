# 🎤 Karaoke Box

A plug-and-play karaoke device for your TV. Plug it in, scan a couple of QR codes with your phone, play a song on Spotify, and the lyrics show up on the TV, line by line, with a left-to-right colour fade that follows the singing.

Karaoke Box runs on an **Arduino UNO Q** (Debian) connected to a TV over HDMI. There is no app to install and no keyboard needed: everything is set up from your phone.

---

## Features

- **Zero-typing setup.** The box creates its own Wi-Fi hotspot on first boot; your phone picks your home Wi-Fi from a captive-portal page.
- **Spotify connection via QR code.** Log in once on your phone. Uses OAuth with PKCE, so no client secret is stored anywhere.
- **Synced lyrics** fetched automatically from [LRCLIB](https://lrclib.net), shown on the TV with the current line highlighted and a smooth colour fade.
- **Album-art background** and a progress bar, in a clean full-screen kiosk display.
- **Phone remote** to nudge the lyric timing (±0.1 s), reset it, or disconnect Spotify.
- **Self-healing network.** If your saved Wi-Fi is not available, the box falls back to hotspot mode so you can set it up again.
- **Starts on boot.** Runs as two systemd services; no login required.

---

## How it works

```
 Phone ──► Karaoke Box hotspot ──► pick home Wi-Fi
                                        │
 Phone ──► QR on TV ──► Spotify login ──► relay.html (GitHub Pages) ──► http://<box-ip>/callback
                                        │
 Box polls Spotify "currently playing" every 2 s ──► fetches synced lyrics from LRCLIB ──► TV
```

1. **Wi-Fi setup.** With no known network, the box starts a hotspot (`KaraokeBox-XXXX`) with a random password. The TV shows two QR codes: one to join the hotspot, one to open the setup page. A captive portal makes the setup page pop up automatically on most phones.
2. **Spotify login.** Once the box is online, the TV shows a QR code for the login page. Spotify only allows `https` redirect URIs, so the redirect goes to a tiny static page (`relay/relay.html`) hosted on GitHub Pages. That page immediately forwards your phone to the box on your home network. It only forwards to private LAN addresses (`10.x.x.x`, `192.168.x.x`, `172.16–31.x.x`) and stores nothing.
3. **Karaoke.** The box polls Spotify's *currently playing* endpoint, looks up synced (`.lrc`) lyrics, and the TV display renders them in time with the song.

---

## Requirements

- Arduino UNO Q (or another Debian-based board with Wi-Fi), a TV or monitor with HDMI
- A Spotify account (Spotify Premium is not required by this project; it only reads what is currently playing)
- A free [Spotify Developer](https://developer.spotify.com/dashboard) app
- A GitHub account to host the relay page (GitHub Pages)

---

## Setup

### 1. Create a Spotify app

1. Go to the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) and create an app.
2. Copy its **Client ID**.
3. Add your **relay URL** (see step 2) as a **Redirect URI** in the app settings. It must match `relay_url` in `config.json` exactly.
4. While the app is in development mode, add the Spotify accounts that will use the box under the app's user management.

### 2. Host the relay page

Spotify requires an `https` redirect URI, so publish `relay/relay.html` with GitHub Pages:

1. Put `relay.html` in a GitHub repository with Pages enabled (for example `https://YOURNAME.github.io/karaoke-box/relay.html`).
2. That full URL is your `relay_url`.

(If you're lazy you can use the relay i host on this page)
[My Relay URL](https://bertramwp.github.io/KaraokeBox/relay/relay.html)

### 3. Configure the box

```bash
cp config.example.json config.json
```

Edit `config.json`:

```json
{
  "spotify_client_id": "PASTE_YOUR_SPOTIFY_CLIENT_ID",
  "relay_url": "https://YOURNAME.github.io/karaoke-box/relay.html",
  "wifi_iface": "wlan0"
}
```

| Key                 | Description                                                    |
| ------------------- | -------------------------------------------------------------- |
| `spotify_client_id` | Client ID of your Spotify app                                  |
| `relay_url`         | Public `https` URL of `relay.html`; also the Spotify redirect URI |
| `wifi_iface`        | Wi-Fi interface name on the board (default `wlan0`)            |

### 4. Install

Copy the project to the board and run the installer as root:

```bash
sudo ./install.sh
sudo reboot
```

The installer:

- installs `network-manager`, `python3-flask`, `python3-requests`, `python3-pip`, `cage` and `chromium`, plus `segno` (QR codes) via pip
- creates a `karaoke` user
- copies the app to `/opt/karaoke-box` and keeps state in `/var/lib/karaoke-box`
- sets up the captive-portal DNS rule (while the box is a hotspot, every domain resolves to the box)
- installs and enables the `karaoke-server` and `karaoke-display` systemd services
- sets the default boot target to graphical

### 5. First run

1. Reboot. After a short while the TV shows the setup screen.
2. **Join the box's Wi-Fi** by scanning the first QR code.
3. **Pick your home Wi-Fi** and enter its password on the page that opens (or scan the second QR code).
4. Switch your phone back to your home Wi-Fi and scan the new **Connect your Spotify** QR code on the TV.
5. Play a song on Spotify. The lyrics appear on the TV.

---

## Using it

### Phone remote

Open `http://<box-ip>/remote` (the TV shows a QR code for it when idle). From there you can:

- see the current track
- shift lyric timing earlier or later in 0.1 s steps if the lyrics feel early or late
- reset the timing
- disconnect Spotify

The timing offset is saved on the box.

### Keyboard shortcuts (on the box)

| Key | Action                    |
| --- | ------------------------- |
| `→` | Lyrics 0.1 s later        |
| `←` | Lyrics 0.1 s earlier      |
| `0` | Reset timing offset       |
| `F` | Toggle fullscreen         |

---

## Project structure

```
KaraokeBox/
├── server.py                  # Flask server: Wi-Fi setup, Spotify auth, lyrics, display API
├── display/index.html         # TV display (runs in Chromium kiosk)
├── relay/relay.html           # HTTPS redirect relay, host on GitHub Pages
├── systemd/
│   ├── karaoke-server.service # Starts server.py
│   └── karaoke-display.service# Starts the kiosk (cage + Chromium) on tty7
├── config.example.json        # Template for config.json
└── install.sh                 # One-shot installer for the board
```

### Server endpoints

| Route                        | Purpose                                        |
| ---------------------------- | ---------------------------------------------- |
| `/`                          | TV display (local) or redirect to setup/remote |
| `/setup`, `POST /api/wifi`   | Choose and join a Wi-Fi network                |
| `/login`, `/callback`        | Spotify OAuth (PKCE) flow                      |
| `/remote`                    | Phone remote page                              |
| `/api/now`                   | Current stage, track, lyrics and playback position |
| `POST /api/offset`           | Adjust or reset the lyric timing               |
| `POST /api/forget`           | Remove stored Spotify tokens                   |
| `/qr.svg?d=…`                | Generates a QR code as SVG                     |

---

## Privacy and security

- Spotify login uses **PKCE**; no client secret is needed or stored.
- Only the read scopes `user-read-currently-playing` and `user-read-playback-state` are requested.
- Tokens and the hotspot password are stored in `/var/lib/karaoke-box/state.json` with `0600` permissions.
- `relay.html` stores nothing and only forwards to private-network addresses.
- The box serves plain HTTP on your local network, so use it on a network you trust.

---

## Troubleshooting

**The TV is stuck on "Starting up…"**
Give it a minute: the box waits about 30 seconds for a saved Wi-Fi network before opening the hotspot. Check the service logs with `journalctl -u karaoke-server -f`.

**The setup page does not pop up on my phone**
Open `http://10.42.0.1/setup` manually, or scan the second QR code.

**Spotify says "Invalid redirect URI"**
`relay_url` in `config.json` must match the Redirect URI in your Spotify app exactly, including the trailing path.

**"Couldn't connect" after logging in to Spotify**
Make sure your phone is on the same Wi-Fi as the box, then scan the QR code on the TV again.

**"No synced lyrics for this song"**
Not every song has time-synced lyrics in LRCLIB. Try another track.

**Lyrics are slightly early or late**
Use the timing buttons on the phone remote, or `←` / `→` on a connected keyboard.

**QR codes are missing**
Install the QR library: `sudo pip3 install --break-system-packages segno`.

---

## Credits

- Lyrics from [LRCLIB](https://lrclib.net)
- Playback data from the [Spotify Web API](https://developer.spotify.com/documentation/web-api)
- Kiosk display with [cage](https://github.com/cage-kiosk/cage) and Chromium
