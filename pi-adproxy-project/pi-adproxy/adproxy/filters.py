"""Filter lists for pi-adproxy: download, parse and match.

Two matching layers:

* HostRules - whole ad/tracker hosts. Checked when the phone asks to CONNECT,
  before anything is decrypted, so it costs only a set lookup.
* Engine    - uBlock-style matching for decrypted requests plus element
  hiding in web pages. Uses Brave's adblock-rust engine when the `adblock`
  package is installed, otherwise a small built-in engine that understands
  the most common rule types.
"""
from __future__ import annotations

import logging
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

try:
    import adblock  # Brave's adblock-rust engine (optional)
except ImportError:
    adblock = None

log = logging.getLogger("adproxy")

LIST_MAX_AGE = 24 * 3600
USER_AGENT = "pi-adproxy/1.0"


# --------------------------------------------------------------------------
# Config helpers
# --------------------------------------------------------------------------

def read_config(path: Path, lower: bool = True) -> list[str]:
    """One entry per line; blank lines and lines starting with '#' are ignored."""
    if not path.exists():
        return []
    entries = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entries.append(line.lower() if lower else line)
    return entries


def host_suffixes(host: str):
    """'a.b.example.com' -> 'a.b.example.com', 'b.example.com', 'example.com'."""
    parts = host.strip(".").split(".")
    for i in range(len(parts) - 1):
        yield ".".join(parts[i:])


def matches(host: str, domains) -> bool:
    """True if host is one of `domains` or a subdomain of one."""
    return any(s in domains for s in host_suffixes(host))


# --------------------------------------------------------------------------
# Downloading
# --------------------------------------------------------------------------

def _cache_path(url: str, cache_dir: Path) -> Path:
    return cache_dir / (re.sub(r"[^A-Za-z0-9._-]+", "_", url)[-150:] + ".txt")


def _get(url: str, cache_dir: Path) -> str:
    path = _cache_path(url, cache_dir)
    if path.exists() and time.time() - path.stat().st_mtime < LIST_MAX_AGE:
        return path.read_text(encoding="utf-8", errors="replace")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as resp:
            text = resp.read().decode("utf-8", "replace")
        path.write_text(text, encoding="utf-8")
        log.info("Downloaded filter list %s", url)
        return text
    except Exception as exc:  # network down, list moved, ...
        if path.exists():
            log.warning("Update failed for %s (%s); using cached copy", url, exc)
            return path.read_text(encoding="utf-8", errors="replace")
        log.warning("Could not download %s: %s", url, exc)
        return ""


def fetch_lists(urls: list[str], cache_dir: Path) -> list[str]:
    """Download (or load cached) filter lists, following '!#include' lines."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    texts = []
    for url in urls:
        text = _get(url, cache_dir)
        if not text:
            continue
        texts.append(text)
        for line in text.splitlines():
            if line.startswith("!#include "):
                sub_url = urllib.parse.urljoin(url, line[len("!#include "):].strip())
                sub_text = _get(sub_url, cache_dir)
                if sub_text:
                    texts.append(sub_text)
    return texts


# --------------------------------------------------------------------------
# Host-level rules (used before decryption)
# --------------------------------------------------------------------------

_HOST = r"([a-z0-9][a-z0-9.-]*\.[a-z0-9-]+)"
_HOST_BLOCK = re.compile(r"^\|\|" + _HOST + r"\^(?:\$(.*))?$")
_HOST_EXCEPT = re.compile(r"^@@\|\|" + _HOST + r"[\^/$|]")
_HOSTS_FILE = re.compile(r"^(?:0\.0\.0\.0|127\.0\.0\.1)\s+" + _HOST + r"\s*$")
# Only rules with these options are safe to apply to a whole host.
_HOST_SAFE_OPTIONS = {"third-party", "3p", "important", "all"}


class HostRules:
    def __init__(self, texts: list[str], extra_allow=()):
        self.block: set[str] = set()
        self.allow: set[str] = set(extra_allow)
        for text in texts:
            for raw in text.splitlines():
                line = raw.strip().lower()
                if not line or line[0] in "![":
                    continue
                if line.startswith("@@"):
                    m = _HOST_EXCEPT.match(line)
                    if m:
                        # Any exception for a host -> never refuse it outright;
                        # the full engine decides per request instead.
                        self.allow.add(m.group(1))
                    continue
                m = _HOST_BLOCK.match(line)
                if m:
                    options = set(filter(None, (m.group(2) or "").split(",")))
                    if options <= _HOST_SAFE_OPTIONS:
                        self.block.add(m.group(1))
                    continue
                m = _HOSTS_FILE.match(line)
                if m:
                    self.block.add(m.group(1))

    def blocked(self, host: str) -> bool:
        host = host.lower()
        return matches(host, self.block) and not matches(host, self.allow)


# --------------------------------------------------------------------------
# Full engines (used after decryption)
# --------------------------------------------------------------------------

_CLASS_ATTR = re.compile(r"""\bclass\s*=\s*["']([^"']+)["']""", re.I)
_ID_ATTR = re.compile(r"""\bid\s*=\s*["']([^"']+)["']""", re.I)


def classes_and_ids(html: str) -> tuple[set[str], set[str]]:
    classes: set[str] = set()
    ids: set[str] = set()
    for m in _CLASS_ATTR.finditer(html):
        classes.update(m.group(1).split())
    for m in _ID_ATTR.finditer(html):
        ids.add(m.group(1).strip())
    return classes, ids


class RustEngine:
    """Brave's adblock-rust: full uBlock/ABP network rules + cosmetic filters."""

    name = "adblock-rust"

    def __init__(self, texts: list[str]):
        filter_set = adblock.FilterSet()
        for text in texts:
            filter_set.add_filter_list(text)
        self._engine = adblock.Engine(filter_set)

    def should_block(self, url: str, source_url: str, request_type: str) -> bool:
        try:
            return bool(self._engine.check_network_urls(url, source_url, request_type).matched)
        except Exception:
            return False

    def hiding_selectors(self, url: str, html: str) -> set[str]:
        try:
            res = self._engine.url_cosmetic_resources(url)
            selectors = set(res.hide_selectors)
            if not res.generichide:
                classes, ids = classes_and_ids(html)
                selectors.update(self._engine.hidden_class_id_selectors(
                    list(classes), list(ids), res.exceptions))
            return selectors
        except Exception as exc:
            log.debug("cosmetic lookup failed for %s: %s", url, exc)
            return set()


_COSMETIC = re.compile(r"^([^#]*)##(.+)$")
_COSMETIC_EXCEPT = re.compile(r"^([^#]*)#@#(.+)$")
_PROCEDURAL = re.compile(
    r":(-abp-[a-z-]+|has-text|upward|xpath|matches-[a-z-]+|min-text-length|watch-attr|"
    r"remove|remove-attr|remove-class|style|others|if|if-not|nth-ancestor|contains)\(")
_LEADING_TOKEN = re.compile(r"^([.#])([A-Za-z0-9_-]+)")


def _usable_selector(sel: str) -> bool:
    return (
        not sel.startswith(("+", "^"))       # scriptlets / HTML filters
        and not any(c in sel for c in "{}<")
        and not _PROCEDURAL.search(sel)      # uBlock-only procedural syntax
        and len(sel) < 500
    )


class FallbackEngine:
    """Built-in engine: host rules + element hiding. No path rules or scriptlets."""

    name = "built-in"

    def __init__(self, texts: list[str], host_rules: HostRules):
        self.hosts = host_rules
        self.generic_class: dict[str, set[str]] = {}
        self.generic_id: dict[str, set[str]] = {}
        self.generic_misc: set[str] = set()
        self.site: dict[str, set[str]] = {}
        self.site_except: dict[str, set[str]] = {}
        generic_except: set[str] = set()

        for text in texts:
            for raw in text.splitlines():
                line = raw.strip()
                if not line or line.startswith("!"):
                    continue
                m = _COSMETIC_EXCEPT.match(line)
                if m:
                    domains, sel = m.group(1).lower(), m.group(2)
                    if domains:
                        for d in domains.split(","):
                            if d and not d.startswith("~"):
                                self.site_except.setdefault(d, set()).add(sel)
                    else:
                        generic_except.add(sel)
                    continue
                m = _COSMETIC.match(line)
                if not m or not _usable_selector(m.group(2)):
                    continue
                domains, sel = m.group(1).lower(), m.group(2)
                if domains:
                    parts = [d for d in domains.split(",") if d]
                    if any(d.startswith("~") for d in parts):
                        continue
                    for d in parts:
                        self.site.setdefault(d, set()).add(sel)
                else:
                    self._add_generic(sel)

        for sel in generic_except:
            self.generic_misc.discard(sel)
            m = _LEADING_TOKEN.match(sel)
            if m:
                index = self.generic_class if m.group(1) == "." else self.generic_id
                index.get(m.group(2), set()).discard(sel)

    def _add_generic(self, sel: str) -> None:
        m = _LEADING_TOKEN.match(sel)
        if m:
            index = self.generic_class if m.group(1) == "." else self.generic_id
            index.setdefault(m.group(2), set()).add(sel)
        else:
            self.generic_misc.add(sel)

    def should_block(self, url: str, source_url: str, request_type: str) -> bool:
        return self.hosts.blocked(urlsplit(url).hostname or "")

    def hiding_selectors(self, url: str, html: str) -> set[str]:
        host = (urlsplit(url).hostname or "").lower()
        selectors = set(self.generic_misc)
        classes, ids = classes_and_ids(html)
        for c in classes:
            selectors.update(self.generic_class.get(c, ()))
        for i in ids:
            selectors.update(self.generic_id.get(i, ()))
        excepted: set[str] = set()
        for d in host_suffixes(host):
            selectors.update(self.site.get(d, ()))
            excepted.update(self.site_except.get(d, ()))
        return selectors - excepted


def build_engine(texts: list[str], host_rules: HostRules):
    if adblock is not None:
        try:
            return RustEngine(texts)
        except Exception as exc:
            log.warning("adblock-rust failed to load (%s); using built-in engine", exc)
    return FallbackEngine(texts, host_rules)
