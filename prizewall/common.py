"""Shared helpers: paths, JSON files, dates and the one polite HTTP client."""

import datetime as _dt
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request

USER_AGENT = "prizewall-bot (+https://github.com/myrinae0/prizewall)"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Set to True by `update --offline` (and by tests). Any attempt to use the
# network while it is set raises NetworkDisabled instead of connecting.
OFFLINE = False


class NetworkDisabled(RuntimeError):
    """Raised when code tries to reach the network in offline mode."""


class FetchError(RuntimeError):
    """Raised when a URL still fails after all retries."""


class Paths:
    """Where the repo keeps its data and site. Tests point this at a temp dir."""

    def __init__(self, root=None):
        self.root = os.path.abspath(root or os.environ.get("PRIZEWALL_ROOT") or REPO_ROOT)
        self.data = os.path.join(self.root, "data")
        self.cards = os.path.join(self.data, "cards.json")
        self.manual = os.path.join(self.data, "manual.json")
        self.latest = os.path.join(self.data, "latest.json")
        self.history = os.path.join(self.data, "history")
        self.site = os.path.join(self.root, "site")
        self.cache = os.path.join(self.root, ".cache")


def today():
    """Today's date in UTC as YYYY-MM-DD (the workflow runs in UTC)."""
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")


def now_iso():
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path, data, compact=False):
    """Write JSON atomically. Returns True if the file content changed."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if compact:
        text = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    else:
        text = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    old = None
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            old = fh.read()
    if old == text:
        return False
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)
    return True


def slugify(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower().replace("'", "")
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def card_id(title, number):
    """Stable id like 'jayce-defender-of-tomorrow-149'."""
    num = (number or "").split("/")[0].lstrip("0") or ""
    return slugify(title) + ("-" + slugify(num) if num else "")


def http_get(url, *, retries=3, backoff=2.0, timeout=30, sleep=time.sleep):
    """GET a URL with our User-Agent, retrying 429/5xx/network errors with backoff.

    Returns the body as text. Raises NetworkDisabled in offline mode and
    FetchError after the last failed try (404 is not retried).
    """
    if OFFLINE:
        raise NetworkDisabled("offline mode: refusing to fetch " + url)
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code not in (408, 425, 429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            last = exc
        if attempt < retries - 1:
            sleep(backoff * (2 ** attempt))
    raise FetchError("%s: %s" % (url, last))
