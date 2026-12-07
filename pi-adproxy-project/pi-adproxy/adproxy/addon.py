"""pi-adproxy: uBlock-style ad removal as a mitmproxy addon.

Started by systemd (see install.sh):  mitmdump -s adproxy/addon.py ...

What happens to each connection from the phone:
  1. CONNECT to a known ad/tracker host   -> refused at once, nothing decrypted.
  2. Bypass-list host, or an app that rejects our certificate (pinning)
                                          -> forwarded untouched, not decrypted.
  3. Everything else                      -> decrypted; ad requests blocked and
                                             ad elements hidden in web pages.
Non-HTML bodies (images, video, API data) are streamed through without
buffering, so they cost the Pi as little as possible.
"""
from __future__ import annotations

import logging
import re
import secrets
import sys
from pathlib import Path

from mitmproxy import http, tls

sys.path.insert(0, str(Path(__file__).resolve().parent))
import filters  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
PINNED_FILE = DATA_DIR / "pinned-hosts.txt"

MAX_HTML_BYTES = 3_000_000
PIN_FAILURES_BEFORE_BYPASS = 2

log = logging.getLogger("adproxy")

_DEST_TYPES = {
    "document": "document",
    "iframe": "subdocument", "frame": "subdocument",
    "script": "script", "worker": "script", "sharedworker": "script", "serviceworker": "script",
    "style": "stylesheet",
    "image": "image",
    "font": "font",
    "audio": "media", "video": "media", "track": "media",
    "object": "object", "embed": "object",
    "empty": "xmlhttprequest",
}

_HEAD_END = re.compile(r"</head\s*>", re.I)
_BODY_START = re.compile(r"<body\b[^>]*>", re.I)


def request_type(req: http.Request) -> str:
    dest = req.headers.get("sec-fetch-dest", "").lower()
    if dest:
        return _DEST_TYPES.get(dest, "other")
    if req.headers.get("sec-fetch-mode", "").lower() == "navigate" \
            or "text/html" in req.headers.get("accept", "").lower():
        return "document"
    return "other"


def blocked_response(rtype: str) -> http.Response:
    if rtype == "script":
        return http.Response.make(200, b"", {"Content-Type": "application/javascript"})
    if rtype == "stylesheet":
        return http.Response.make(200, b"", {"Content-Type": "text/css"})
    return http.Response.make(204)


def add_style_nonce(policy: str, nonce: str) -> str:
    """Allow our <style nonce=...> under a Content-Security-Policy, changing nothing else."""
    directives = [d.strip() for d in policy.split(";") if d.strip()]
    names = [d.split()[0].lower() for d in directives]
    for name in ("style-src-elem", "style-src", "default-src"):
        if name in names:
            i = names.index(name)
            break
    else:
        return policy  # inline styles are not restricted
    tokens = directives[i].split()[1:]
    lowered = [t.lower() for t in tokens]
    has_nonce_or_hash = any(t.startswith(("'nonce-", "'sha256-", "'sha384-", "'sha512-")) for t in lowered)
    if "'unsafe-inline'" in lowered and not has_nonce_or_hash:
        return policy  # inline styles already allowed; adding a nonce would disable that
    tokens = [t for t in tokens if t.lower() != "'none'"]
    directives[i] = " ".join([names[i], *tokens, f"'nonce-{nonce}'"])
    return "; ".join(directives)


def inject_style(html: str, css: str, nonce: str | None) -> str:
    attr = f' nonce="{nonce}"' if nonce else ""
    tag = f'<style id="pi-adproxy"{attr}>{css}</style>'
    m = _HEAD_END.search(html)
    if m:
        return html[:m.start()] + tag + html[m.start():]
    m = _BODY_START.search(html)
    if m:
        return html[:m.end()] + tag + html[m.end():]
    return tag + html


class AdProxy:
    def __init__(self):
        self.host_rules: filters.HostRules | None = None
        self.engine = None
        self.allow: set[str] = set()
        self.bypass: set[str] = set()
        self.pinned: set[str] = set()
        self._tls_failures: dict[str, int] = {}
        self._blocked = 0

    # -- startup -----------------------------------------------------------

    def load(self, loader):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        urls = filters.read_config(CONFIG_DIR / "filter-lists.txt", lower=False)
        texts = filters.fetch_lists(urls, DATA_DIR / "lists")
        self.allow = set(filters.read_config(CONFIG_DIR / "allow-hosts.txt"))
        self.host_rules = filters.HostRules(texts, extra_allow=self.allow)
        self.engine = filters.build_engine(texts, self.host_rules)
        self.bypass = set(filters.read_config(CONFIG_DIR / "bypass-domains.txt"))
        self.pinned = set(filters.read_config(PINNED_FILE))
        log.info(
            "pi-adproxy ready: %d filter lists, %d ad hosts, engine=%s, %d bypass domains, %d pinned hosts",
            len(texts), len(self.host_rules.block), self.engine.name, len(self.bypass), len(self.pinned),
        )

    # -- before decryption ---------------------------------------------------

    def http_connect(self, flow: http.HTTPFlow):
        host = flow.request.host.lower()
        if self.host_rules.blocked(host):
            self._count(host, "connect")
            flow.response = http.Response.make(403, b"Blocked by pi-adproxy", {"Content-Type": "text/plain"})

    def tls_clienthello(self, data: tls.ClientHelloData):
        host = (data.client_hello.sni or "").lower()
        if host and (host in self.pinned or filters.matches(host, self.bypass)):
            data.ignore_connection = True  # pass through encrypted, untouched

    def tls_failed_client(self, data: tls.TlsData):
        host = (data.conn.sni or "").lower()
        if not host or host in self.pinned or filters.matches(host, self.bypass):
            return
        failures = self._tls_failures.get(host, 0) + 1
        self._tls_failures[host] = failures
        if failures < PIN_FAILURES_BEFORE_BYPASS:
            return
        self.pinned.add(host)
        try:
            with PINNED_FILE.open("a", encoding="utf-8") as f:
                f.write(host + "\n")
        except OSError as exc:
            log.warning("could not save pinned host %s: %s", host, exc)
        log.info("%s rejects our certificate (pinned app); passing it through from now on", host)

    # -- after decryption ----------------------------------------------------

    def request(self, flow: http.HTTPFlow):
        if flow.response is not None:
            return
        req = flow.request
        host = req.pretty_host.lower()
        if filters.matches(host, self.allow):
            return
        rtype = request_type(req)
        if rtype == "document":
            return  # never blank out the page the user opened
        if self.host_rules.blocked(host):
            self._count(host, "request")
            flow.response = blocked_response(rtype)
            return
        source = req.headers.get("referer") or req.headers.get("origin") or ""
        if not source or source == "null":
            source = req.pretty_url
        if self.engine.should_block(req.pretty_url, source, rtype):
            self._count(host, "request")
            flow.response = blocked_response(rtype)

    def responseheaders(self, flow: http.HTTPFlow):
        resp = flow.response
        ctype = resp.headers.get("content-type", "").lower()
        length = resp.headers.get("content-length", "")
        if "text/html" not in ctype or (length.isdigit() and int(length) > MAX_HTML_BYTES):
            resp.stream = True  # don't buffer: just forward the bytes

    def response(self, flow: http.HTTPFlow):
        resp = flow.response
        if resp.stream or resp.status_code != 200 or flow.request.method != "GET":
            return
        if "text/html" not in resp.headers.get("content-type", "").lower():
            return
        html = resp.get_text(strict=False)
        if not html:
            return
        selectors = sorted(
            s for s in self.engine.hiding_selectors(flow.request.pretty_url, html)
            if not any(c in s for c in "{}<")
        )
        if not selectors:
            return
        css = "\n".join(f"{s}{{display:none!important}}" for s in selectors)
        nonce = None
        policies = resp.headers.get_all("content-security-policy")
        if policies:
            nonce = secrets.token_urlsafe(16)
            resp.headers.set_all("content-security-policy", [add_style_nonce(p, nonce) for p in policies])
        resp.text = inject_style(html, css, nonce)

    # -- helpers ---------------------------------------------------------------

    def _count(self, host: str, where: str) -> None:
        self._blocked += 1
        log.debug("blocked (%s): %s", where, host)
        if self._blocked % 200 == 0:
            log.info("%d ad/tracker requests blocked so far", self._blocked)


addons = [AdProxy()]
