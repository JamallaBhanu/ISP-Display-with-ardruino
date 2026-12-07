#!/usr/bin/env python3
"""Serves the proxy auto-config (PAC) file and the CA certificate to phones.

  http://<pi-ip>:8081/          -> setup page
  http://<pi-ip>:8081/proxy.pac -> tells the phone which traffic goes via the Pi
  http://<pi-ip>:8081/cert      -> mitmproxy CA certificate (public part only)

Heavy media hosts, bypass hosts and learned pinned hosts are sent DIRECT, so
the Pi never has to carry that traffic.
"""
from __future__ import annotations

import argparse
import html
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import filters  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BYPASS_FILE = ROOT / "config" / "bypass-domains.txt"
PINNED_FILE = ROOT / "data" / "pinned-hosts.txt"
# Public certificate only. NEVER serve mitmproxy-ca.pem: it contains the private key.
CERT_FILE = ROOT / "data" / "mitmproxy" / "mitmproxy-ca-cert.pem"

PAC_TEMPLATE = """// pi-adproxy proxy auto-config
var PROXY = %(proxy)s;
var DIRECT_DOMAINS = %(direct)s;

function FindProxyForURL(url, host) {
  host = host.toLowerCase();
  if (isPlainHostName(host) || dnsDomainIs(host, ".local") ||
      /^(10|127)\\.|^192\\.168\\.|^172\\.(1[6-9]|2[0-9]|3[01])\\.|^169\\.254\\./.test(host)) {
    return "DIRECT";
  }
  for (var i = 0; i < DIRECT_DOMAINS.length; i++) {
    var d = DIRECT_DOMAINS[i];
    if (host === d || dnsDomainIs(host, "." + d)) {
      return "DIRECT";
    }
  }
  return PROXY;
}
"""

INDEX_TEMPLATE = """<!doctype html>
<html><head><meta name="viewport" content="width=device-width, initial-scale=1">
<title>pi-adproxy</title>
<style>body{font-family:system-ui,sans-serif;max-width:40em;margin:2em auto;padding:0 1em;line-height:1.5}
code{background:#eee;padding:2px 6px;border-radius:4px;word-break:break-all}</style></head>
<body>
<h1>pi-adproxy</h1>
<p><b>1. Proxy setting</b> &mdash; set your Wi-Fi proxy to <i>Automatic</i> with this URL:<br>
<code>%(pac_url)s</code></p>
<p><b>2. Certificate</b> &mdash; <a href="/cert">download the certificate</a>, install it,
and (iPhone) turn on full trust for it. See the README for the exact steps.</p>
</body></html>
"""


class Handler(BaseHTTPRequestHandler):
    proxy_port = 8080
    pac_port = 8081

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/proxy.pac", "/wpad.dat"):
            self._send(200, "application/x-ns-proxy-autoconfig", self._pac().encode())
        elif path in ("/cert", "/cert.pem"):
            if CERT_FILE.exists():
                self._send(200, "application/x-x509-ca-cert", CERT_FILE.read_bytes(),
                           {"Content-Disposition": 'attachment; filename="pi-adproxy-ca.pem"'})
            else:
                self._send(503, "text/plain", b"Certificate not created yet. Is the adproxy service running?")
        elif path == "/":
            pac_url = f"http://{self._local_ip()}:{self.pac_port}/proxy.pac"
            body = INDEX_TEMPLATE % {"pac_url": html.escape(pac_url)}
            self._send(200, "text/html; charset=utf-8", body.encode())
        else:
            self._send(404, "text/plain", b"Not found")

    def _local_ip(self) -> str:
        return self.connection.getsockname()[0]  # the Pi address the phone used

    def _pac(self) -> str:
        direct = sorted(set(filters.read_config(BYPASS_FILE)) | set(filters.read_config(PINNED_FILE)))
        proxy = f"PROXY {self._local_ip()}:{self.proxy_port}; DIRECT"  # DIRECT if the Pi is down
        return PAC_TEMPLATE % {"proxy": json.dumps(proxy), "direct": json.dumps(direct)}

    def _send(self, code: int, ctype: str, body: bytes, headers: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description="pi-adproxy PAC/certificate server")
    parser.add_argument("--bind", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--proxy-port", type=int, default=8080)
    args = parser.parse_args()
    Handler.proxy_port = args.proxy_port
    Handler.pac_port = args.port
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    print(f"PAC server on http://{args.bind}:{args.port}/proxy.pac", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
