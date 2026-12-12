#!/usr/bin/env python3
"""Prepare every asset the Remotion composition needs.

Input : $JOB_DIR/script.json and $JOB_DIR/raw_tweet.json in job mode;
        build/script.json and build/raw_tweet.json in standalone mode.
Output: public/hero.(png|jpg)      supplied job hero or legacy generated hero
        public/broll.mp4           Pexels vertical clip
        public/avatar.jpg          tweet author avatar (if the URL is usable)
        public/audio/s1..s5.mp3    voiceover, one file per scene
        public/{whoosh,pop,bg_music}.mp3  (synthesised only if missing)
        public/fonts/Montserrat.ttf       (downloaded only if missing)
        $JOB_DIR/props.json, ig_caption.txt, yt_title.txt and yt_description.txt
        (or the legacy src/props.json and out/ paths without JOB_DIR)

Every network step has timeouts, retries and a fallback, so a flaky mobile
connection degrades the video instead of killing the run.

Safety rules enforced here:
  * Downloads are public-internet only. DNS is pinned to a validated public IP,
    redirects are followed manually and re-validated, so a scraped avatar URL
    or a provider-supplied URL can never reach the phone LAN, a loopback
    service or a cloud metadata endpoint.
  * Provider credentials never travel to a downloaded host, proxies and
    netrc are ignored (trust_env=False) and secrets are redacted from logs.
  * HTTP 429 is treated as throttling: back off once, then use the fallback.
  * Unverified tweets are hedged. If the post reads like a rumour,
    "Reportedly" is added to the narration, the on-screen copy and the
    published caption/title before anything is rendered.

Exit codes: 0 ok, 2 bad script/tweet, 3 voiceover failed (unrecoverable).
Voice: TTS_ENGINE=auto uses Pocket TTS with voice/my_voice.wav when it exists, else Piper, else edge-tts.
"""
from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urljoin, urlsplit

import requests

ROOT = Path(__file__).resolve().parent.parent
PUBLIC = ROOT / "public"
AUDIO_DIR = PUBLIC / "audio"
FONT_DIR = PUBLIC / "fonts"
BUILD = ROOT / "build"
OUT = ROOT / "out"
SRC = ROOT / "src"
JOB_DIR = Path(os.environ["JOB_DIR"]).expanduser().resolve() if os.environ.get("JOB_DIR") else None
INPUT_DIR = JOB_DIR or BUILD
JOB_OUTPUT = JOB_DIR or OUT
PROPS_PATH = (JOB_DIR / "props.json") if JOB_DIR else (SRC / "props.json")
PREPARE_REPORT_PATH = (JOB_DIR / "prepare_report.json") if JOB_DIR else (BUILD / "prepare_report.json")

SCENE_IDS = ["s1", "s2", "s3", "s4", "s5"]
MIN_SCENE = {"s1": 3.2, "s2": 4.0, "s3": 4.5, "s4": 4.5, "s5": 3.6}
VOICE_LEAD = 0.12  # seconds of silence before the voice starts in a scene
SCENE_TAIL = 0.30  # breathing room after the last word
MAX_TOTAL = 45.0
MIN_TOTAL = 25.0

CHANNEL = os.environ.get("CHANNEL_HANDLE", "Randomly Wired")
VOICE = os.environ.get("TTS_VOICE", "en-US-AndrewNeural")
FALLBACK_VOICES = ["en-US-GuyNeural", "en-US-AriaNeural"]
RATE = os.environ.get("TTS_RATE", "+12%")  # edge-tts only
TTS_ENGINE = os.environ.get("TTS_ENGINE", "auto").lower()  # auto | pocket | piper | edge
VOICE_SAMPLE = Path(os.environ.get("VOICE_SAMPLE", str(ROOT / "voice" / "my_voice.wav")))
PIPER_MODEL = os.environ.get("PIPER_MODEL", "")
TTS_SPEED = float(os.environ.get("TTS_SPEED", "1.12"))  # local engines, same pace as edge +12%
# faster-whisper alignment needs ~0.5-1 GB RAM. Set TTS_WHISPER=0 on a small phone
# to skip it and use estimated word timings instead.
USE_WHISPER = os.environ.get("TTS_WHISPER", "1").strip().lower() not in ("0", "false", "no")

HERO_STYLE = (
    ", cinematic, ultra detailed, dramatic lighting, dark teal and cyan palette, "
    "vertical composition, no text, no letters, no logos, no watermark"
)
FONT_URL = "https://github.com/google/fonts/raw/main/ofl/montserrat/Montserrat%5Bwght%5D.ttf"

# Download limits (bytes) and network guards.
MAX_REDIRECTS = 3
HERO_MAX_BYTES = 12 * 1024 * 1024
HERO_JSON_MAX_BYTES = 24 * 1024 * 1024
ALLOWED_PORTS = {80, 443}
MIN_DOWNLOAD_BYTES = 1024

REPORT: dict[str, Any] = {"fallbacks": [], "warnings": []}


def log(msg: str) -> None:
    print(f"[prepare] {msg}", file=sys.stderr, flush=True)


def die(code: int, msg: str) -> None:
    log(f"FATAL: {msg}")
    sys.exit(code)


def fallback(what: str) -> None:
    REPORT["fallbacks"].append(what)
    log(f"fallback used: {what}")


def warn(what: str) -> None:
    REPORT["warnings"].append(what)
    log(f"WARNING: {what}")


# --------------------------------------------------------------------------- #
# Secret redaction: nothing from .env may ever reach the log or a report
# --------------------------------------------------------------------------- #
_SECRET_ENV_NAMES = (
    "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_ACCOUNT_ID",
    "PEXELS_API_KEY",
    "NVIDIA_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "ANTHROPIC_API_KEY",
)


def _secret_values() -> list[str]:
    values = []
    for name in _SECRET_ENV_NAMES:
        raw = os.environ.get(name, "")
        if raw and len(raw) >= 8:
            values.append(raw)
    return values


def redact(text: Any) -> str:
    """Remove anything that looks like a credential from a log line."""
    out = str(text)
    for value in _secret_values():
        out = out.replace(value, "***")
    out = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{10,}", r"\1***", out)
    out = re.sub(r"(?i)((?:api[_-]?key|token|secret|password)\s*[=:]\s*)\S{8,}", r"\1***", out)
    out = re.sub(r"(?i)([?&](?:key|token|access_token)=)[^&\s]{8,}", r"\1***", out)
    return out


# --------------------------------------------------------------------------- #
# Public-only HTTP boundary
#
# The scraped tweet and the provider APIs decide some of the URLs we fetch, so
# every fetch goes through this boundary:
#   * only http/https, no credentials in the URL, no exotic ports
#   * the hostname must resolve exclusively to public addresses
#   * DNS is pinned to the validated address for the life of the request, so a
#     second DNS answer cannot re-point the connection at an internal host
#   * redirects are followed manually and every hop is validated again
#   * response type, size and magic bytes are checked before the file is used
# --------------------------------------------------------------------------- #
class UnsafeURLError(RuntimeError):
    """Raised when a URL points somewhere the pipeline must not fetch."""


class ThrottledError(RuntimeError):
    """Raised when a provider answers 429 (rate limit)."""


_REAL_GETADDRINFO = socket.getaddrinfo
_PINNED_HOSTS: dict[str, list[tuple[int, str]]] = {}
_PIN_LOCK = threading.RLock()


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _is_public_ip(raw: str) -> bool:
    """True only for globally routable unicast addresses."""
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if addr.is_multicast or not addr.is_global:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        # Transition forms can smuggle an IPv4 target past a naive check.
        if addr.ipv4_mapped or addr.sixtofour or addr.teredo:
            return False
        if addr in ipaddress.ip_network("64:ff9b::/96"):
            return False
    return True


def _pinned_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    """socket.getaddrinfo replacement that honours the pinned-address table."""
    key = str(host).lower().rstrip(".") if host else ""
    with _PIN_LOCK:
        entries = _PINNED_HOSTS.get(key)
    if entries:
        results = []
        for fam, ip in entries:
            if family not in (0, socket.AF_UNSPEC, fam):
                continue
            if type not in (0, socket.SOCK_STREAM):
                continue
            sockaddr = (ip, port, 0, 0) if fam == socket.AF_INET6 else (ip, port)
            results.append((fam, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", sockaddr))
        if results:
            return results
        raise socket.gaierror(socket.EAI_NONAME, f"no pinned address for {key}")
    return _REAL_GETADDRINFO(host, port, family, type, proto, flags)


def _install_dns_pin() -> None:
    if getattr(socket.getaddrinfo, "_vts_pinned", False):
        return
    pinned = _pinned_getaddrinfo
    pinned._vts_pinned = True  # type: ignore[attr-defined]
    socket.getaddrinfo = pinned  # type: ignore[assignment]


_install_dns_pin()


class _PinnedHost:
    """Pin one hostname to an already validated list of addresses."""

    def __init__(self, host: str, ips: list[tuple[int, str]]):
        self.key = host.lower().rstrip(".")
        self.ips = ips

    def __enter__(self) -> "_PinnedHost":
        with _PIN_LOCK:
            _PINNED_HOSTS[self.key] = self.ips
        return self

    def __exit__(self, *_exc: Any) -> None:
        with _PIN_LOCK:
            _PINNED_HOSTS.pop(self.key, None)


def _validate_public_url(url: str):
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:  # malformed IPv6 literal or a non-numeric port
        raise UnsafeURLError(f"malformed URL: {exc}") from exc
    if parts.scheme not in ("http", "https"):
        raise UnsafeURLError("only http and https URLs are allowed")
    if "@" in parts.netloc:
        raise UnsafeURLError("URLs with embedded credentials are not allowed")
    host = (parts.hostname or "").strip().rstrip(".")
    if not host:
        raise UnsafeURLError("URL has no host")
    if "." not in host and not _is_ip_literal(host):
        raise UnsafeURLError("single-label hostnames are not allowed")
    port = port or (443 if parts.scheme == "https" else 80)
    if port not in ALLOWED_PORTS:
        raise UnsafeURLError(f"port {port} is not allowed")
    return parts, host, port


def _resolve_public_ips(host: str, port: int) -> list[tuple[int, str]]:
    try:
        infos = _REAL_GETADDRINFO(host, port, 0, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"host does not resolve: {exc}") from exc
    resolved: list[tuple[int, str]] = []
    for fam, _typ, _proto, _canon, sockaddr in infos:
        ip = sockaddr[0]
        if not _is_public_ip(ip):
            # Fail closed: a host with even one private answer is rejected.
            raise UnsafeURLError("host resolves to a private, loopback or reserved address")
        resolved.append((fam, ip))
    if not resolved:
        raise UnsafeURLError("host has no usable address")
    return resolved


def _session() -> requests.Session:
    """A session that ignores proxy env vars and .netrc."""
    s = requests.Session()
    s.trust_env = False
    s.max_redirects = MAX_REDIRECTS
    return s


def _head_bytes(path: Path, count: int = 16) -> bytes:
    try:
        with path.open("rb") as fh:
            return fh.read(count)
    except OSError:
        return b""


def _magic_image(path: Path) -> bool:
    head = _head_bytes(path, 12)
    return head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8\xff") or head.startswith(b"GIF8")


def _magic_mp4(path: Path) -> bool:
    head = _head_bytes(path, 12)
    return len(head) >= 12 and head[4:8] == b"ftyp"


def _magic_font(path: Path) -> bool:
    head = _head_bytes(path, 4)
    return head in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"ttcf")


def _read_capped(response: requests.Response, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    for chunk in response.iter_content(chunk_size=1 << 16):
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise RuntimeError(f"response too large (> {max_bytes // (1024 * 1024)} MB)")
        chunks.append(chunk)
    return b"".join(chunks)


def download(
    url: str,
    dest: Path,
    max_mb: int = 60,
    timeout: tuple = (8, 45),
    headers: Optional[dict] = None,
    content_types: Optional[list[str]] = None,
    magic: Optional[Any] = None,
) -> None:
    """Download a public file with SSRF protection, a size cap and format checks."""
    max_bytes = int(max_mb * 1024 * 1024)
    request_headers = {k: v for k, v in (headers or {}).items()}
    current = url
    tmp = dest.with_suffix(dest.suffix + ".part")
    written = 0
    tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        for _hop in range(MAX_REDIRECTS + 1):
            _parts, host, port = _validate_public_url(current)
            ips = _resolve_public_ips(host, port)
            with _PinnedHost(host, ips), _session() as sess:
                response = sess.get(
                    current,
                    stream=True,
                    timeout=timeout,
                    headers=request_headers,
                    allow_redirects=False,
                )
                with response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("Location")
                        if not location:
                            raise UnsafeURLError("redirect without a Location header")
                        nxt = urljoin(current, location)
                        if urlsplit(nxt).netloc.lower() != urlsplit(current).netloc.lower():
                            # Never carry credentials to a different host.
                            request_headers = {
                                k: v
                                for k, v in request_headers.items()
                                if k.lower() not in ("authorization", "cookie", "proxy-authorization")
                            }
                        current = nxt
                        continue
                    if response.status_code == 429:
                        raise ThrottledError("provider is rate limiting this download")
                    if response.status_code != 200:
                        raise RuntimeError(f"HTTP {response.status_code} while downloading")
                    ctype = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                    if content_types and ctype:
                        allowed = any(
                            ctype == t or ctype.startswith(t.rstrip("/") + "/") for t in content_types
                        )
                        if not allowed:
                            raise RuntimeError(f"unexpected content type '{ctype}'")
                    length = response.headers.get("Content-Length")
                    if length and length.isdigit() and int(length) > max_bytes:
                        raise RuntimeError(f"download too large (> {max_mb} MB)")
                    with tmp.open("wb") as fh:
                        for chunk in response.iter_content(chunk_size=1 << 16):
                            if not chunk:
                                continue
                            written += len(chunk)
                            if written > max_bytes:
                                raise RuntimeError(f"download too large (> {max_mb} MB)")
                            fh.write(chunk)
                    break
        else:
            raise UnsafeURLError("too many redirects")

        if written < MIN_DOWNLOAD_BYTES:
            raise RuntimeError("downloaded file is empty")
        if magic and not magic(tmp):
            raise RuntimeError("downloaded file has an unexpected format")
        tmp.replace(dest)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


# --------------------------------------------------------------------------- #
# Input loading
# --------------------------------------------------------------------------- #
def load_json_file(path: Path) -> Any:
    raw = path.read_text(encoding="utf-8-sig").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)  # LLMs love code fences
    return json.loads(raw)


def load_script() -> dict[str, Any]:
    path = INPUT_DIR / "script.json"
    if not path.exists():
        die(2, f"{path} not found (the validated script must be written first)")
    try:
        data = load_json_file(path)
    except Exception as exc:  # noqa: BLE001
        die(2, f"{path} is not valid JSON: {redact(exc)}")
    if not isinstance(data, dict):
        die(2, "script.json must be a JSON object")

    nar = data.get("narration")
    if isinstance(nar, list) and len(nar) >= 5:
        nar = {sid: nar[i] for i, sid in enumerate(SCENE_IDS)}
    if not isinstance(nar, dict):
        die(2, "script.json needs narration {s1..s5}")
    clean: dict[str, str] = {}
    for sid in SCENE_IDS:
        text = clean_tts_text(str(nar.get(sid, "")))
        if not text:
            die(2, f"narration.{sid} is empty")
        clean[sid] = text
    data["narration"] = clean

    words = [w for w in re.split(r"\s+", str(data.get("hook", "")).strip()) if w]
    if not words:
        die(2, "script.json needs a hook")
    if len(words) > 5:
        REPORT["warnings"].append("hook longer than 5 words, trimmed")
        words = words[:5]
    data["hook"] = " ".join(words)
    return data


def clean_tts_text(text: str) -> str:
    text = re.sub(r"https?://\S+", "", text)
    text = text.replace("*", "").replace("#", "").replace("_", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def pick(d: dict, *keys: str, default: Any = None) -> Any:
    for k in keys:
        v = d.get(k)
        if v not in (None, "", [], {}):
            return v
    return default


def normalize_tweet() -> dict[str, Any]:
    path = INPUT_DIR / "raw_tweet.json"
    if not path.exists():
        die(2, "build/raw_tweet.json not found")
    try:
        raw = load_json_file(path)
    except Exception as exc:  # noqa: BLE001
        die(2, f"raw_tweet.json is not valid JSON: {redact(exc)}")
    if isinstance(raw, list):
        raw = raw[0] if raw else {}
    if not isinstance(raw, dict):
        die(2, "raw_tweet.json must be an object (or a list with one object)")

    user = pick(raw, "user", "author", "account", default={})
    if not isinstance(user, dict):
        user = {}
    text = str(pick(raw, "full_text", "text", "content", "tweet", "body", default=""))
    text = re.sub(r"https?://t\.co/\S+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        die(2, "raw_tweet.json has no tweet text")
    if len(text) > 280:
        text = text[:277].rstrip() + "..."

    name = str(pick(user, "name", "display_name", "displayName", default=pick(raw, "name", "display_name", "author_name", default="Tech Insider")))
    handle = str(pick(user, "screen_name", "username", "handle", default=pick(raw, "handle", "username", "screen_name", "author_handle", default="techinsider")))
    handle = "@" + handle.lstrip("@")
    avatar = pick(user, "profile_image_url_https", "profile_image_url", "avatar", "avatar_url", default=pick(raw, "avatar", "avatar_url", "profile_image_url", "profile_image"))
    verified = bool(pick(user, "verified", "is_verified", "is_blue_verified", default=pick(raw, "verified", "is_verified", default=False)))
    date = pick(raw, "created_at", "date", "time", "timestamp", "posted_at")
    return {
        "name": name[:40],
        "handle": handle[:30],
        "text": text,
        "verified": verified,
        "avatar_url": avatar if isinstance(avatar, str) and avatar.startswith("http") else None,
        "date": str(date)[:32] if date else None,
    }


# --------------------------------------------------------------------------- #
# Rumour hedging: never publish an unverified claim as fact
# --------------------------------------------------------------------------- #
RUMOR_MARKERS = (
    r"\brumou?rs?\b",
    r"\brumou?red\b",
    r"\brumou?ring\b",
    r"\ballegedly\b",
    r"\balleged\b",
    r"\breportedly\b",
    r"\bsources? (?:say|said|tell|told)\b",
    r"\binsiders? (?:say|said|told)\b",
    r"\bclaim(?:s|ed|ing)?\b",
    r"\bunconfirmed\b",
    r"\bnot (?:yet )?confirmed\b",
    r"\bno confirmation\b",
    r"\bleak(?:s|ed|ing)?\b",
    r"\bsaid to be\b",
    r"\bsaid to\b",
    r"\bin talks\b",
    r"\bexpected to\b",
    r"\bapparently\b",
    r"\bsupposedly\b",
    r"\bpurported(?:ly)?\b",
    r"\bconsidering\b",
    r"\bplanning to\b",
    r"\bplans? to\b",
    r"\bgoing to\b",
    r"\bpossibly\b",
    r"\bpotentially\b",
    r"\bsecretly\b",
    r"\bexclusive\b",
)

HEDGE_WORDS = (
    "reportedly",
    "allegedly",
    "apparently",
    "supposedly",
    "purportedly",
    "rumored",
    "rumoured",
    "claims",
    "claimed",
    "reported",
    "unconfirmed",
    "alleged",
    "says",
    "said",
)

RUMOR_RE = re.compile("|".join(RUMOR_MARKERS), re.IGNORECASE)


def looks_unverified(text: str) -> bool:
    """True when the wording signals a rumour, leak or unconfirmed report."""
    return bool(RUMOR_RE.search(text or ""))


def has_hedge(text: str) -> bool:
    low = (text or "").lower()
    return any(word in low for word in HEDGE_WORDS)


def hedge_sentence(text: str) -> str:
    """Prefix a sentence with 'Reportedly' without mangling proper nouns."""
    clean = (text or "").strip()
    if not clean:
        return clean
    first, rest = clean[0], clean[1:]
    if first.isalpha() and first.islower():
        first = first.upper()
    return f"Reportedly, {first}{rest}"


def hedge_short(text: str, max_words: int) -> str:
    """Prefix a short on-screen string with the hedge and keep it short."""
    clean = (text or "").strip()
    if not clean:
        return clean
    words = clean.split()
    budget = max(1, max_words - 1)
    return " ".join(["Reportedly"] + words[:budget])


def apply_rumor_hedging(script: dict[str, Any], tweet_text: str) -> dict[str, Any]:
    """Hedge every piece of copy when the source post is not confirmed."""
    result: dict[str, Any] = {"detected": False, "hedged": False, "applied": []}
    if not looks_unverified(tweet_text):
        return result
    result["detected"] = True

    narration = script.get("narration") or {}
    if not has_hedge(" ".join(str(v) for v in narration.values())):
        first = SCENE_IDS[0]
        narration[first] = hedge_sentence(str(narration.get(first, "")))
        result["applied"].append(f"narration.{first}")
    script["narration"] = narration

    if not has_hedge(str(script.get("hook", ""))):
        script["hook"] = hedge_short(str(script.get("hook", "")), 5)
        result["applied"].append("hook")

    for field in ("takeaway", "key_point"):
        value = script.get(field)
        if value and not has_hedge(str(value)):
            script[field] = hedge_sentence(str(value))
            result["applied"].append(field)

    for field in ("ig_caption", "yt_title"):
        value = script.get(field)
        if value and not has_hedge(str(value)):
            script[field] = hedge_sentence(str(value))
            result["applied"].append(field)

    result["hedged"] = bool(result["applied"])
    if result["hedged"]:
        warn(
            "the tweet looks like an unverified report; added 'Reportedly' to "
            + ", ".join(result["applied"])
        )
    return result


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _is_throttle(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status == 429:
        return True
    if isinstance(exc, ThrottledError):
        return True
    return "429" in str(exc) and "rate" in str(exc).lower()


def retry(fn, tries: int = 3, base_delay: float = 2.0, label: str = "step"):
    """Retry a network step, but treat HTTP 429 as throttling (back off, then stop)."""
    last: Optional[Exception] = None
    throttles = 0
    for i in range(tries):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last = exc
            if _is_throttle(exc):
                throttles += 1
                if throttles >= 2:
                    log(f"{label}: provider is throttling (429), giving up -> fallback")
                    raise
                delay = max(30.0, base_delay * (i + 1) * 3)
                log(f"{label}: provider is throttling (429), waiting {delay:.0f}s before one retry")
                time.sleep(delay)
                continue
            log(f"{label} attempt {i + 1}/{tries} failed: {redact(exc)}")
            time.sleep(base_delay * (i + 1))
    raise last if last else RuntimeError(label)


def ffprobe_duration(path: Path) -> Optional[float]:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=20,
        ).stdout.strip()
        return float(out) if out else None
    except Exception:  # noqa: BLE001
        return None


def run_ffmpeg(args: list[str]) -> bool:
    try:
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], capture_output=True, text=True, timeout=120)
        return r.returncode == 0
    except Exception as exc:  # noqa: BLE001
        log(f"ffmpeg failed: {redact(exc)}")
        return False


def available_ram_mb() -> Optional[int]:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except Exception:  # noqa: BLE001
        pass
    return None


def describe_asset(path: Path, synthesized: bool) -> dict[str, Any]:
    exists = path.exists()
    return {
        "present": exists,
        "source": "synthesized" if (exists and synthesized) else ("user-supplied" if exists else "missing"),
        "bytes": path.stat().st_size if exists else 0,
    }


# --------------------------------------------------------------------------- #
# Static assets (fonts, SFX, music): synthesise or download if missing
# --------------------------------------------------------------------------- #
def ensure_static_assets() -> dict[str, Any]:
    PUBLIC.mkdir(exist_ok=True)
    FONT_DIR.mkdir(parents=True, exist_ok=True)

    font = FONT_DIR / "Montserrat.ttf"
    if not font.exists():
        try:
            retry(
                lambda: download(
                    FONT_URL,
                    font,
                    max_mb=5,
                    timeout=(8, 30),
                    content_types=["font", "application/octet-stream", "binary/octet-stream"],
                    magic=_magic_font,
                ),
                tries=2,
                label="font",
            )
        except Exception as exc:  # noqa: BLE001
            fallback(f"Montserrat.ttf not downloaded ({redact(exc)}) -> system 'fonts-montserrat' or a sans fallback will be used")

    synthesized = set()
    whoosh = PUBLIC / "whoosh.mp3"
    if not whoosh.exists():
        ok = run_ffmpeg([
            "-f", "lavfi", "-i", "anoisesrc=d=0.7:c=pink:a=0.5",
            "-af", "highpass=f=500,lowpass=f=6000,afade=t=in:d=0.2,afade=t=out:st=0.25:d=0.45",
            "-c:a", "libmp3lame", "-b:a", "128k", str(whoosh),
        ])
        if ok:
            synthesized.add("whoosh.mp3")
        fallback("whoosh.mp3 synthesised" if ok else "whoosh.mp3 missing and could not be synthesised")

    pop = PUBLIC / "pop.mp3"
    if not pop.exists():
        ok = run_ffmpeg([
            "-f", "lavfi", "-i", "sine=frequency=760:duration=0.14",
            "-af", "afade=t=out:st=0.02:d=0.12,volume=0.9",
            "-c:a", "libmp3lame", "-b:a", "128k", str(pop),
        ])
        if ok:
            synthesized.add("pop.mp3")
        fallback("pop.mp3 synthesised" if ok else "pop.mp3 missing and could not be synthesised")

    music = PUBLIC / "bg_music.mp3"
    if not music.exists():
        ok = run_ffmpeg([
            "-f", "lavfi", "-i", "sine=frequency=55:duration=40",
            "-f", "lavfi", "-i", "sine=frequency=82.4:duration=40",
            "-f", "lavfi", "-i", "sine=frequency=110:duration=40",
            "-filter_complex", "[0][1][2]amix=inputs=3:normalize=0,tremolo=f=2:d=0.35,volume=0.8",
            "-c:a", "libmp3lame", "-b:a", "128k", str(music),
        ])
        if ok:
            synthesized.add("bg_music.mp3")
        fallback("bg_music.mp3 synthesised placeholder (add real music to public/)" if ok else "bg_music.mp3 missing")

    assets = {
        "logo.png": describe_asset(PUBLIC / "logo.png", False),
        "bg_music.mp3": describe_asset(PUBLIC / "bg_music.mp3", "bg_music.mp3" in synthesized),
        "whoosh.mp3": describe_asset(PUBLIC / "whoosh.mp3", "whoosh.mp3" in synthesized),
        "pop.mp3": describe_asset(PUBLIC / "pop.mp3", "pop.mp3" in synthesized),
        "fonts/Montserrat.ttf": describe_asset(font, False),
    }
    REPORT["assets"] = assets
    REPORT["licensing_note"] = (
        "Only publish music, SFX, logos and fonts you own or have a royalty-free "
        "licence for. Files marked 'synthesized' are generated by ffmpeg on this "
        "device and carry no third-party rights; files marked 'user-supplied' are "
        "yours to clear."
    )
    return {"hasLogo": assets["logo.png"]["present"]}


def clean_previous_run() -> None:
    for pattern in ("hero.*", "broll.mp4", "avatar.jpg"):
        for f in PUBLIC.glob(pattern):
            f.unlink(missing_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    for f in AUDIO_DIR.glob("*"):
        f.unlink(missing_ok=True)
    if JOB_DIR is None:
        OUT.mkdir(exist_ok=True)
        for f in OUT.glob("*"):
            if f.is_file():
                f.unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# Hero handoff: integrated jobs never call an image provider
# --------------------------------------------------------------------------- #
def prepare_hero(prompt: str) -> Optional[str]:
    if JOB_DIR is None:
        return generate_hero(prompt)
    for name in ("hero.png", "hero.jpg"):
        supplied = JOB_DIR / name
        if not supplied.is_file():
            continue
        if supplied.stat().st_size > HERO_MAX_BYTES or not _magic_image(supplied):
            die(2, f"supplied job hero is invalid: {supplied}")
        PUBLIC.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(supplied, PUBLIC / name)
        REPORT["hero_source"] = "job"
        return name
    fallback("job hero missing -> animated gradient; Cloudflare was not called")
    return None


# --------------------------------------------------------------------------- #
# Cloudflare Workers AI hero image
# --------------------------------------------------------------------------- #
def generate_hero(prompt: str) -> Optional[str]:
    account = os.environ.get("CLOUDFLARE_ACCOUNT_ID")
    token = os.environ.get("CLOUDFLARE_API_TOKEN")
    if not account or not token:
        fallback("hero image skipped (CLOUDFLARE_* not set) -> animated gradient")
        return None
    model = os.environ.get("CF_IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell")
    url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}"
    payload: dict[str, Any] = {"prompt": (prompt.strip() + HERO_STYLE)[:1900]}
    if "flux" in model:
        payload["steps"] = 6

    def call() -> bytes:
        with _session() as sess:
            with sess.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
                timeout=(10, 75),
                stream=True,
                allow_redirects=False,
            ) as response:
                if response.status_code == 429:
                    raise ThrottledError("Cloudflare is rate limiting image generation")
                if response.status_code in (301, 302, 303, 307, 308):
                    raise RuntimeError("Cloudflare returned a redirect (refused)")
                response.raise_for_status()
                ctype = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if ctype.startswith("image/"):
                    return _read_capped(response, HERO_MAX_BYTES)
                body = json.loads(_read_capped(response, HERO_JSON_MAX_BYTES).decode("utf-8", "replace"))
                b64 = (body.get("result") or {}).get("image")
                if not b64:
                    raise RuntimeError(f"no image in response: {redact(str(body)[:200])}")
                return base64.b64decode(b64, validate=False)

    try:
        data = retry(call, tries=3, base_delay=3, label="cloudflare image")
        if not data:
            raise RuntimeError("empty image payload")
        if data[:4] == b"\x89PNG":
            name = "hero.png"
        elif data[:2] == b"\xff\xd8":
            name = "hero.jpg"
        else:
            raise RuntimeError("unknown image format")
        if len(data) > HERO_MAX_BYTES:
            raise RuntimeError("hero image too large")
        (PUBLIC / name).write_bytes(data)
        return name
    except Exception as exc:  # noqa: BLE001
        fallback(f"hero image failed ({redact(exc)}) -> animated gradient")
        return None


# --------------------------------------------------------------------------- #
# Pexels vertical B-roll
# --------------------------------------------------------------------------- #
def fetch_broll(query: str) -> tuple[Optional[str], float]:
    key = os.environ.get("PEXELS_API_KEY")
    if not key:
        fallback("B-roll skipped (PEXELS_API_KEY not set) -> animated grid")
        return None, 0.0
    queries = [q for q in dict.fromkeys([query, "technology", "futuristic technology abstract", "data center"]) if q]
    for q in queries:
        try:
            def search(q: str = q) -> requests.Response:
                with _session() as sess:
                    response = sess.get(
                        "https://api.pexels.com/videos/search",
                        headers={"Authorization": key},
                        params={"query": q, "orientation": "portrait", "size": "medium", "per_page": 15},
                        timeout=(8, 20),
                        allow_redirects=False,
                    )
                    if response.status_code == 429:
                        raise ThrottledError("Pexels is rate limiting this account")
                    response.raise_for_status()
                    return response

            r = retry(search, tries=2, label=f"pexels search '{q}'")
            for video in r.json().get("videos", []):
                dur = float(video.get("duration") or 0)
                if dur < 5:
                    continue
                files = [
                    f for f in video.get("video_files", [])
                    if f.get("file_type") == "video/mp4" and f.get("width") and f.get("height")
                    and f["height"] > f["width"] and f["height"] >= 1080
                ]
                if not files:
                    continue
                big = [f for f in files if f["height"] >= 1280]
                chosen = min(big, key=lambda f: f["height"]) if big else max(files, key=lambda f: f["height"])
                try:
                    retry(
                        lambda link=chosen["link"]: download(
                            link,
                            PUBLIC / "broll.mp4",
                            max_mb=60,
                            timeout=(8, 60),
                            content_types=["video"],
                            magic=_magic_mp4,
                        ),
                        tries=2,
                        label="pexels download",
                    )
                    return "broll.mp4", min(dur, ffprobe_duration(PUBLIC / "broll.mp4") or dur)
                except Exception as exc:  # noqa: BLE001
                    log(f"download failed for a clip, trying the next one: {redact(exc)}")
        except Exception as exc:  # noqa: BLE001
            log(f"pexels query '{q}' failed: {redact(exc)}")
    fallback("B-roll unavailable -> animated grid")
    return None, 0.0


def fetch_avatar(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    url = re.sub(r"_normal(\.\w+)$", r"_400x400\1", url)  # larger X avatar
    try:
        retry(
            lambda: download(
                url,
                PUBLIC / "avatar.jpg",
                max_mb=3,
                timeout=(6, 15),
                content_types=["image"],
                magic=_magic_image,
            ),
            tries=2,
            label="avatar",
        )
        return "avatar.jpg"
    except Exception as exc:  # noqa: BLE001
        fallback(f"avatar unavailable ({redact(exc)}) -> initial letter")
        return None


# --------------------------------------------------------------------------- #
# Voiceover: local voice cloning (Pocket TTS), Piper, or edge-tts, with word timestamps
# --------------------------------------------------------------------------- #
def estimate_words(text: str, duration: float, offset: float = 0.0) -> list[dict[str, Any]]:
    tokens = text.split()
    if not tokens:
        return []
    weights = [len(t) + (4 if re.search(r"[.,!?;:]$", t) else 0) + 2 for t in tokens]
    total = float(sum(weights))
    usable = max(duration - 0.1, 0.5)
    out, cursor = [], offset
    for tok, w in zip(tokens, weights):
        span = usable * w / total
        out.append({"text": tok, "start": round(cursor, 3), "end": round(cursor + span, 3)})
        cursor += span
    return out


def finish_scene(sid: str, text: str, dest: Path, words: list[dict[str, Any]], audio_dur: float) -> dict[str, Any]:
    """Shift word times by the voice lead and compute the scene length."""
    expected = len(text.split())
    if len(words) < max(2, int(expected * 0.5)):  # sentence-only boundaries or missing events
        fallback(f"{sid}: word timestamps missing -> estimated from text length")
        words = estimate_words(text, audio_dur)
    for w in words:
        w["start"] = round(w["start"] + VOICE_LEAD, 3)
        w["end"] = round(w["end"] + VOICE_LEAD, 3)
    duration = max(MIN_SCENE[sid], VOICE_LEAD + audio_dur + SCENE_TAIL)
    return {"duration": round(duration, 3), "audio": f"audio/{sid}.mp3", "words": words}


# ---- engine 1: edge-tts (cloud, needs internet) ---------------------------- #
async def _tts_once(text: str, voice: str, dest: Path) -> list[dict[str, Any]]:
    import edge_tts  # imported lazily so local-only setups do not need it

    try:
        comm = edge_tts.Communicate(text, voice, rate=RATE, boundary="WordBoundary")
    except TypeError:  # edge-tts < 7 has no boundary argument (word events are the default)
        comm = edge_tts.Communicate(text, voice, rate=RATE)
    words: list[dict[str, Any]] = []
    with open(dest, "wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 1e7
                words.append({"text": chunk["text"], "start": start, "end": start + chunk["duration"] / 1e7})
    if dest.stat().st_size < 1500:
        raise RuntimeError("edge-tts returned almost no audio")
    return words


def synth_scene_edge(sid: str, text: str) -> dict[str, Any]:
    dest = AUDIO_DIR / f"{sid}.mp3"
    voices = [VOICE] + [v for v in FALLBACK_VOICES if v != VOICE]
    words: list[dict[str, Any]] = []
    ok = False
    for voice in voices:
        for attempt in range(3):
            try:
                words = asyncio.run(asyncio.wait_for(_tts_once(text, voice, dest), timeout=60))
                ok = True
                break
            except Exception as exc:  # noqa: BLE001
                log(f"tts {sid} voice={voice} attempt {attempt + 1}/3 failed: {redact(exc)}")
                time.sleep(2 * (attempt + 1))
        if ok:
            break
    if not ok:
        die(3, f"edge-tts failed for scene {sid} (check mobile data, then re-run)")
    audio_dur = ffprobe_duration(dest)
    if not audio_dur:
        audio_dur = (words[-1]["end"] + 0.15) if words else dest.stat().st_size * 8 / 48000
    return finish_scene(sid, text, dest, words, audio_dur)


# ---- engine 2/3: local, offline (Pocket TTS voice cloning, Piper) ----------- #
class PocketEngine:
    """Kyutai Pocket TTS: CPU-only zero-shot voice cloning from a short WAV of YOUR voice."""

    native_speed = False

    def __init__(self, sample: Path):
        if not sample.exists():
            raise RuntimeError(f"voice sample not found: {sample} (run scripts/prepare_voice.sh)")
        self.sample = sample
        self.model = None
        self.state = None
        self.cli = shutil.which("pocket-tts")
        try:
            from pocket_tts import TTSModel  # type: ignore

            self.model = TTSModel.load_model()
            self.state = self.model.get_state_for_audio_prompt(str(sample))
        except Exception as exc:  # noqa: BLE001  (API drift or not installed -> try the CLI)
            log(f"pocket-tts python API unavailable ({redact(exc)}); trying the CLI")
            self.model = None
        if self.model is None and not self.cli:
            raise RuntimeError("pocket-tts is not installed (pip install pocket-tts scipy)")

    def synth(self, text: str, wav: Path) -> None:
        if self.model is not None:
            import scipy.io.wavfile as wavfile  # type: ignore

            audio = self.model.generate_audio(self.state, text)
            wavfile.write(str(wav), self.model.sample_rate, audio.numpy())
        else:
            subprocess.run(
                [self.cli, "generate", "--voice", str(self.sample), "--text", text, "--output", str(wav)],
                check=True, capture_output=True, timeout=600,
            )


class PiperEngine:
    """Piper: very fast CPU TTS. Use a Piper .onnx voice (your own trained one, or a stock one)."""

    native_speed = True

    def __init__(self, model: str):
        self.exe = shutil.which("piper")
        if not self.exe:
            raise RuntimeError("piper is not installed (pip install piper-tts)")
        if not model or not Path(model).exists():
            raise RuntimeError(f"PIPER_MODEL not found: {model!r}")
        self.model = model

    def synth(self, text: str, wav: Path) -> None:
        subprocess.run(
            [self.exe, "--model", self.model, "--output_file", str(wav), "--length_scale", f"{1.0 / TTS_SPEED:.3f}"],
            input=text.encode("utf-8"), check=True, capture_output=True, timeout=300,
        )


_WHISPER = None


def whisper_words(path: Path) -> Optional[list[tuple[str, float, float]]]:
    """Word timings by transcribing our own audio with faster-whisper (optional dependency)."""
    global _WHISPER
    if not USE_WHISPER:
        return None
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except ImportError:
        return None
    if _WHISPER is None:
        _WHISPER = WhisperModel(os.environ.get("WHISPER_MODEL", "tiny.en"), device="cpu", compute_type="int8")
    segments, _ = _WHISPER.transcribe(str(path), language="en", word_timestamps=True)
    return [(w.word.strip(), float(w.start), float(w.end)) for s in segments for w in (s.words or [])]


def align_local(mp3: Path, text: str, audio_dur: float) -> list[dict[str, Any]]:
    tokens = text.split()
    got = None
    try:
        got = whisper_words(mp3)
    except Exception as exc:  # noqa: BLE001
        log(f"whisper alignment failed: {redact(exc)}")
    if got:
        if len(got) == len(tokens):  # same word count: use real timings with our own spelling
            return [{"text": t, "start": s, "end": e} for t, (_, s, e) in zip(tokens, got)]
        start, end = got[0][1], got[-1][2]  # otherwise spread words over the real speech span
        return estimate_words(text, end - start, offset=start)
    return estimate_words(text, audio_dur)


def synth_scene_local(engine: Any, sid: str, text: str) -> dict[str, Any]:
    wav = AUDIO_DIR / f"{sid}.wav"
    dest = AUDIO_DIR / f"{sid}.mp3"
    engine.synth(text, wav)
    af = "loudnorm=I=-16:TP=-1.5:LRA=11"
    if not engine.native_speed and abs(TTS_SPEED - 1.0) > 0.01:
        af = f"atempo={TTS_SPEED:.3f}," + af  # pitch-preserving speed-up, same pace as the +12% edge voice
    if not run_ffmpeg(["-i", str(wav), "-af", af, "-ar", "44100", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "128k", str(dest)]):
        raise RuntimeError("ffmpeg could not convert the local TTS audio")
    wav.unlink(missing_ok=True)
    audio_dur = ffprobe_duration(dest)
    if not audio_dur or audio_dur < 0.3:
        raise RuntimeError("local TTS produced empty audio")
    return finish_scene(sid, text, dest, align_local(dest, text, audio_dur), audio_dur)


def pick_engine() -> str:
    if TTS_ENGINE != "auto":
        return TTS_ENGINE
    if VOICE_SAMPLE.exists():
        return "pocket"
    return "piper" if PIPER_MODEL else "edge"


def build_voice(narration: dict[str, str]) -> dict[str, Any]:
    engine = pick_engine()
    log(f"TTS engine: {engine}")
    REPORT["tts_engine"] = engine
    ram = available_ram_mb()
    if ram is not None:
        REPORT["ram_available_mb"] = ram
    if engine == "pocket":
        warn(
            "Pocket TTS plus Whisper can need 1 GB or more of RAM. Close other apps, "
            "or set TTS_ENGINE=piper (fast, low RAM) or TTS_WHISPER=0 (skip alignment)."
        )
        if ram is not None and ram < 1500:
            warn(f"only {ram} MB of RAM available; consider TTS_ENGINE=piper or TTS_WHISPER=0")
    if engine in ("pocket", "piper"):
        try:
            eng = PocketEngine(VOICE_SAMPLE) if engine == "pocket" else PiperEngine(PIPER_MODEL)
            return {sid: synth_scene_local(eng, sid, narration[sid]) for sid in SCENE_IDS}
        except Exception as exc:  # noqa: BLE001
            if os.environ.get("TTS_FALLBACK_EDGE", "1") != "1":
                die(3, f"local TTS '{engine}' failed: {redact(exc)}")
            fallback(f"local TTS '{engine}' failed ({redact(exc)}) -> edge-tts for the WHOLE video (one voice only)")
            REPORT["tts_engine"] = "edge (fallback)"
            for f in AUDIO_DIR.glob("*"):
                f.unlink(missing_ok=True)
    return {sid: synth_scene_edge(sid, narration[sid]) for sid in SCENE_IDS}


# --------------------------------------------------------------------------- #
# Stats, bars, captions, titles
# --------------------------------------------------------------------------- #
def fmt_number(v: float, decimals: int) -> str:
    return f"{v:,.{decimals}f}"


def to_float(x: Any) -> Optional[float]:
    try:
        return float(str(x).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def infer_decimals(v: float) -> int:
    if float(v).is_integer():
        return 0
    return min(2, len(str(v).split(".")[1]))


def coerce_stats(items: Any) -> list[dict[str, Any]]:
    out = []
    for it in (items or [])[:3]:
        if not isinstance(it, dict):
            continue
        v = to_float(it.get("value"))
        if v is None:
            continue
        dec = it.get("decimals")
        dec = int(dec) if isinstance(dec, (int, float)) else infer_decimals(v)
        out.append({
            "label": str(it.get("label", ""))[:60],
            "value": v,
            "prefix": str(it.get("prefix", ""))[:4],
            "suffix": str(it.get("suffix", ""))[:6],
            "decimals": max(0, min(2, dec)),
        })
    return out


def coerce_comparison(cmp_: Any) -> Optional[dict[str, Any]]:
    if not isinstance(cmp_, dict):
        return None
    bars = []
    for b in (cmp_.get("bars") or [])[:4]:
        if not isinstance(b, dict):
            continue
        v = to_float(b.get("value"))
        if v is None or v < 0:
            continue
        bars.append({
            "label": str(b.get("label", ""))[:28],
            "value": v,
            "display": str(b.get("display") or fmt_number(v, infer_decimals(v))),
            "highlight": bool(b.get("highlight", False)),
        })
    if len(bars) < 2:
        return None
    if not any(b["highlight"] for b in bars):
        max(bars, key=lambda b: b["value"])["highlight"] = True
    return {"title": str(cmp_.get("title", ""))[:70], "bars": bars}


def build_caption(script: dict[str, Any]) -> str:
    text = str(script.get("ig_caption") or script["hook"])
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()][:2]
    lines = [re.sub(r"#\w+", "", ln).strip() for ln in lines] or [script["hook"]]
    tags: list[str] = []
    for t in script.get("hashtags") or []:
        t = "#" + re.sub(r"[^\w]", "", str(t).lstrip("#"))
        if len(t) > 1 and t.lower() not in [x.lower() for x in tags]:
            tags.append(t)
    for t in ["#AI", "#Tech", "#TechNews", "#RandomlyWired", "#FutureTech"]:
        if len(tags) >= 5:
            break
        if t.lower() not in [x.lower() for x in tags]:
            tags.append(t)
    return "\n".join(lines) + "\n\n" + " ".join(tags[:8]) + "\n"


def build_title(script: dict[str, Any]) -> str:
    title = re.sub(r"#\w+", "", str(script.get("yt_title") or script["hook"].title())).strip()
    title = re.sub(r"\s+", " ", title)
    if len(title) > 55:
        title = title[:55].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return title[:55]


def build_youtube_description(script: dict[str, Any]) -> str:
    raw = str(script.get("yt_description") or script["hook"]).strip()
    lines = []
    for line in raw.splitlines():
        clean = re.sub(r"#\w+", "", line).strip()
        if clean:
            lines.append(clean)
    body = "\n".join(lines[:4]) or str(script["hook"]).strip()

    tags: list[str] = []
    defaults = ["#AI", "#Tech", "#TechNews", "#RandomlyWired", "#FutureTech"]
    for value in list(script.get("hashtags") or []) + defaults:
        tag = "#" + re.sub(r"[^\w]", "", str(value).lstrip("#"))
        if len(tag) > 1 and tag.lower() != "#shorts" and tag.lower() not in [x.lower() for x in tags]:
            tags.append(tag)
        if len(tags) == 5:
            break
    suffix = "\n\n" + " ".join(tags[:8]) + "\n#Shorts\n"
    body_budget = 4500 - len(suffix)
    if len(body) > body_budget:
        body = body[:body_budget].rstrip()
    return body + suffix


# --------------------------------------------------------------------------- #
def main() -> None:
    started = time.time()
    if JOB_DIR is not None:
        JOB_DIR.mkdir(parents=True, exist_ok=True)
    script = load_script()
    tweet = normalize_tweet()
    rumor = apply_rumor_hedging(script, tweet["text"])
    REPORT["rumor"] = rumor
    flags = ensure_static_assets()
    clean_previous_run()

    # Network jobs run in parallel while the voiceover renders in the main thread.
    with ThreadPoolExecutor(max_workers=3) as pool:
        hero_f = pool.submit(prepare_hero, str(script.get("hero_prompt") or script["hook"]))
        broll_f = pool.submit(fetch_broll, str(script.get("broll_query") or "technology"))
        avatar_f = pool.submit(fetch_avatar, tweet["avatar_url"])
        scenes = build_voice(script["narration"])
        hero = hero_f.result()
        broll, broll_dur = broll_f.result()
        avatar = avatar_f.result()

    for sid in SCENE_IDS:
        planned = (script.get("production") or {}).get("scenes") or []
        if len(planned) == len(SCENE_IDS):
            scene = planned[SCENE_IDS.index(sid)]
            planned_duration = float(scene.get("end_seconds", 0)) - float(scene.get("start_seconds", 0))
            if planned_duration > 0:
                scenes[sid]["duration"] = max(scenes[sid]["duration"], planned_duration)
    total = round(sum(s["duration"] for s in scenes.values()), 3)
    if total < MIN_TOTAL:
        scenes["s5"]["duration"] = round(scenes["s5"]["duration"] + MIN_TOTAL - total, 3)
        total = MIN_TOTAL
    if total > MAX_TOTAL:
        die(2, f"video is {total}s long (limit {MAX_TOTAL}s)")

    takeaway = str(script.get("takeaway") or script["hook"])
    props = {
        "channelHandle": CHANNEL,
        "hasLogo": flags["hasLogo"],
        "hook": script["hook"],
        "heroImage": hero,
        "tweet": {
            "name": tweet["name"], "handle": tweet["handle"], "text": tweet["text"],
            "verified": tweet["verified"], "avatar": avatar, "date": tweet["date"],
        },
        "stats": coerce_stats(script.get("stats")),
        "comparison": coerce_comparison(script.get("comparison")),
        "keyPoint": str(script.get("key_point") or takeaway.replace("*", ""))[:120],
        "brollVideo": broll,
        "brollDuration": round(broll_dur, 2),
        "takeaway": takeaway[:140],
        "outroLine": str(script.get("outro_line") or f"Follow {CHANNEL} so you never miss the next AI breakthrough")[:140],
        "voiceLead": VOICE_LEAD,
        "rumorHedged": bool(rumor.get("hedged")),
        "scenes": scenes,
        "totalDuration": total,
        "production": script.get("production"),
    }
    PROPS_PATH.parent.mkdir(parents=True, exist_ok=True)
    JOB_OUTPUT.mkdir(parents=True, exist_ok=True)
    PREPARE_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    PROPS_PATH.write_text(json.dumps(props, indent=2, ensure_ascii=False), encoding="utf-8")
    (JOB_OUTPUT / "ig_caption.txt").write_text(build_caption(script), encoding="utf-8")
    (JOB_OUTPUT / "yt_title.txt").write_text(build_title(script) + "\n", encoding="utf-8")
    (JOB_OUTPUT / "yt_description.txt").write_text(build_youtube_description(script), encoding="utf-8")

    REPORT["seconds"] = round(time.time() - started, 1)
    REPORT["totalDuration"] = total
    REPORT["heroImage"] = hero
    REPORT["brollVideo"] = broll
    REPORT["avatar"] = avatar
    PREPARE_REPORT_PATH.write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    log(f"done in {REPORT['seconds']}s, video length {total}s, fallbacks: {REPORT['fallbacks'] or 'none'}")


if __name__ == "__main__":
    main()
