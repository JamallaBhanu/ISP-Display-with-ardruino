# pi-adproxy

uBlock-style ad removal for **one phone**, running on a **Raspberry Pi Zero 2 W**.

It's a decrypting proxy (mitmproxy) with an ad-removal addon that uses the same
filter lists as uBlock Origin. To keep the Pi from choking, only small traffic
goes through it. Video, images and downloads go straight from the internet to
your phone.

```
                         ┌──────────── Pi Zero 2 W ────────────┐
Phone ── PAC file says ──▶│ ad/tracker host?  → refused (cheap)  │──▶ Internet
 │       "use the Pi"     │ pinned/bypass?    → passed through   │
 │                        │ everything else   → decrypt, strip   │
 │                        │                     ads, re-encrypt  │
 │                        └──────────────────────────────────────┘
 └── video, images, banking, Apple/Google system traffic ─────────▶ Internet (DIRECT)
```

## Requirements

- Raspberry Pi Zero 2 W (or any Pi) with **Raspberry Pi OS Lite (64-bit)**
- SSH access, and the Pi on the same Wi-Fi/network as the phone
- A fixed IP for the Pi (set a DHCP reservation in your router)
- Recommended: USB-OTG Ethernet adapter so the Pi is wired to the router

## Install

On the Pi:

```bash
sudo apt install -y git
git clone https://github.com/<your-username>/pi-adproxy.git
cd pi-adproxy
sudo bash install.sh
```

The installer sets up swap, installs mitmproxy in its own Python environment,
creates the services and prints your PAC URL. The first install takes a while on
a Pi Zero 2 W (installing mitmproxy can take 10+ minutes).

It runs two services and a timer:

| Service | Port | What it does |
|---|---|---|
| `adproxy` | 8080 | mitmproxy + ad-removal addon |
| `adproxy-pac` | 8081 | serves `proxy.pac`, the certificate and a setup page |
| `adproxy-refresh.timer` | – | restarts the proxy at 04:30 daily to refresh filter lists |

## Phone setup

Replace `PI_IP` with the address the installer printed. You can also open
`http://PI_IP:8081/` on the phone for links.

### iPhone (recommended: most apps follow the proxy and trust the certificate)

1. **Proxy:** Settings → Wi-Fi → tap ⓘ next to your network → *Configure Proxy* →
   **Automatic** → URL `http://PI_IP:8081/proxy.pac` → Save.
2. **Certificate:** in **Safari**, open `http://PI_IP:8081/cert` → *Allow*.
3. Settings → General → **VPN & Device Management** → tap the *mitmproxy* profile → **Install**.
4. Settings → General → About → **Certificate Trust Settings** → turn on full trust for *mitmproxy*.

### Android (browsers only)

1. **Proxy:** Settings → Wi-Fi → long-press your network → *Modify* → *Advanced* →
   Proxy: **Proxy Auto-Config** → PAC URL `http://PI_IP:8081/proxy.pac`.
2. **Certificate:** download `http://PI_IP:8081/cert`, then Settings → Security →
   *Encryption & credentials* → *Install a certificate* → **CA certificate**
   (menu names vary by phone).
3. Chrome trusts it automatically. Firefox: Settings → About Firefox → tap the logo
   5 times → back to Settings → *Secret settings* → enable *Use third party CA certificates*.

Android apps ignore user-installed certificates, so apps won't be filtered. The proxy
detects this and stops decrypting those hosts (see below).

## How pinned apps are handled

Apps like YouTube, Instagram and banking apps only accept their own certificates.
When an app rejects the proxy's certificate twice, its host is saved to
`data/pinned-hosts.txt` and from then on:

- the proxy forwards it without decrypting, and
- the PAC file sends it DIRECT, so it skips the Pi completely.

The first time you open such an app it may fail to load once or twice; just retry.

## Configuration

Files are in `/opt/pi-adproxy/config/`:

| File | Purpose |
|---|---|
| `filter-lists.txt` | uBlock/ABP filter list URLs (EasyList, EasyPrivacy, uBlock filters, Peter Lowe; optional Indian list) |
| `bypass-domains.txt` | never decrypted and sent DIRECT: media CDNs, Apple/Google system services, banks |
| `allow-hosts.txt` | never blocked; add a host here if blocking breaks something |

After editing: `sudo systemctl restart adproxy adproxy-pac`
(and turn the phone's Wi-Fi off and on so it reloads the PAC file).

## Useful commands

```bash
journalctl -u adproxy -f                 # live log
systemctl status adproxy adproxy-pac     # are they running?
sudo systemctl restart adproxy           # reload filter lists/config
cat /opt/pi-adproxy/data/pinned-hosts.txt
```

**Update:** `cd pi-adproxy && git pull && sudo bash install.sh` (your config files are kept).
**Remove:** `sudo bash uninstall.sh`, then remove the proxy setting and certificate from the phone.

## Filter engines

- **adblock-rust** (Brave's engine, used if a prebuilt `adblock` package exists for
  your Pi): full uBlock/ABP network rules plus element hiding.
- **Built-in** (fallback): blocks ad/tracker hosts and hides ad elements, but doesn't
  support path-based rules.

The log line `pi-adproxy ready: ... engine=...` tells you which one is active.

## Limitations

- **Not everything:** YouTube/Instagram/banking apps are pinned and pass through
  unfiltered. Ads stitched into streams (Twitch, JioHotstar, Spotify) can't be removed.
- **No uBlock scriptlets** (`+js(...)`), so anti-adblock walls and ads on the YouTube
  *website* aren't handled.
- **Speed:** browsing is fine; heavy pages are a bit slower than direct.
- **PAC only covers apps that follow the phone's proxy setting.**

## Security

- The CA private key (`/opt/pi-adproxy/data/mitmproxy/mitmproxy-ca.pem`) can decrypt
  your phone's traffic. Never copy or share it, and don't put this repo's `data/`
  folder on GitHub (it's in `.gitignore`).
- Never port-forward 8080/8081 on your router. This is for your home network only.
- Uninstalling deletes the key. Also remove the certificate from your phone.
