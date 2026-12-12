#!/usr/bin/env python3
"""Offline self-test for the safety rules in scripts/prepare_assets.py.

Run it on the phone before a long unattended run:
    python3 scripts/selftest.py

It needs no network, no API keys and no ffmpeg, and it never downloads
anything. Exit code 0 means every check passed.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import socket
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

spec = importlib.util.spec_from_file_location("prepare_assets", ROOT / "scripts" / "prepare_assets.py")
assert spec and spec.loader
pa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pa)

FAILURES: list[str] = []
CHECKS = 0


def check(condition: bool, label: str) -> None:
    global CHECKS
    CHECKS += 1
    if condition:
        print(f"  ok   {label}")
    else:
        print(f"  FAIL {label}")
        FAILURES.append(label)


def must_refuse(url: str, label: str) -> None:
    try:
        parts, host, port = pa._validate_public_url(url)
        pa._resolve_public_ips(host, port)
    except pa.UnsafeURLError:
        check(True, label)
        return
    except Exception as exc:  # noqa: BLE001
        check(False, f"{label} (wrong error: {type(exc).__name__}: {exc})")
        return
    check(False, f"{label} (URL was accepted)")


print("1. SSRF: private and malformed targets are refused")
must_refuse("http://127.0.0.1/x", "loopback IPv4")
must_refuse("http://169.254.169.254/latest/meta-data/", "cloud metadata")
must_refuse("http://10.0.0.5/x", "rfc1918 10/8")
must_refuse("http://192.168.1.1/x", "rfc1918 192.168/16")
must_refuse("http://172.16.0.1/x", "rfc1918 172.16/12")
must_refuse("http://[::1]/x", "IPv6 loopback")
must_refuse("http://[::ffff:127.0.0.1]/x", "IPv4-mapped IPv6")
must_refuse("http://[fd00::1]/x", "IPv6 unique local")
must_refuse("http://0.0.0.0/x", "unspecified address")
must_refuse("http://100.64.0.1/x", "carrier grade NAT")
must_refuse("http://localhost/x", "single-label host")
must_refuse("ftp://example.com/x", "non-http scheme")
must_refuse("http://user:pass@example.com/x", "credentials in the URL")
must_refuse("http://example.com:8080/x", "non standard port")
must_refuse("https://example.com:22/x", "ssh port")

print("2. DNS pinning: the connection can only use the validated address")
ips = [(socket.AF_INET, "203.0.113.10"), (socket.AF_INET, "198.51.100.5")]
with pa._PinnedHost("pinned.example", ips):
    got = socket.getaddrinfo("pinned.example", 443, 0, socket.SOCK_STREAM)
    resolved = {entry[4][0] for entry in got}
    check(resolved == {"203.0.113.10", "198.51.100.5"}, "only the pinned addresses are returned")
try:
    got = socket.getaddrinfo("pinned.example", 443, 0, socket.SOCK_STREAM)
    leaked = any(entry[4][0] in {"203.0.113.10", "198.51.100.5"} for entry in got)
except socket.gaierror:
    leaked = False  # the real resolver ran and the fake host does not exist
check(not leaked, "the pin is removed again after the request")

print("3. Secrets are redacted from logs and reports")
os.environ["CLOUDFLARE_API_TOKEN"] = "super-secret-token-value"
os.environ["PEXELS_API_KEY"] = "pexels-secret-value"
redacted = pa.redact("failed for token super-secret-token-value key pexels-secret-value")
check("super-secret-token-value" not in redacted, "environment secrets are masked")
check("pexels-secret-value" not in redacted, "the second secret is masked")
check(pa.redact("Authorization: Bearer abcdefghijklmnopqrstuvwxyz").count("***") == 1, "bearer tokens are masked")
del os.environ["CLOUDFLARE_API_TOKEN"]
del os.environ["PEXELS_API_KEY"]

print("4. HTTP 429 is throttling, not a broken asset")
class _Resp:
    status_code = 429


class _Err(Exception):
    response = _Resp()


check(pa._is_throttle(_Err()), "a 429 response is detected")
check(not pa._is_throttle(RuntimeError("connection reset")), "a normal error is not throttling")

print("5. Rumours are hedged")
check(pa.looks_unverified("Sources say the model leaked last night"), "a source claim is a rumour")
check(pa.looks_unverified("Reportedly OpenAI is working on GPT-6"), "reportedly is a rumour")
check(not pa.looks_unverified("The company officially launched the product today"), "a confirmed launch is not a rumour")

script = {
    "narration": {sid: f"Scene {sid} text." for sid in pa.SCENE_IDS},
    "hook": "GPT-6 JUST LEAKED",
    "takeaway": "Small teams win",
    "key_point": "Open models are closing the gap",
    "ig_caption": "They leaked the numbers.",
    "yt_title": "The leak that changes AI benchmarks",
}
result = pa.apply_rumor_hedging(script, "Sources say GPT-6 leaked and the numbers are wild")
check(result["detected"] and result["hedged"], "the rumour is detected and hedged")
check("Reportedly" in script["narration"]["s1"], "the narration is hedged")
check("Reportedly" in script["hook"], "the hook is hedged")
check("Reportedly" in script["takeaway"], "the takeaway is hedged")
check("Reportedly" in script["ig_caption"], "the caption is hedged")
check("Reportedly" in script["yt_title"], "the title is hedged")
check(len(script["hook"].split()) <= 5, "the hedged hook is still at most 5 words")

already = {
    "narration": {sid: "Reportedly, the claim is out." for sid in pa.SCENE_IDS},
    "hook": "Reportedly GPT-6 LEAKED",
    "takeaway": "Reportedly, small teams win",
    "key_point": "Reportedly, the gap is closing",
    "ig_caption": "Reportedly, they leaked the numbers.",
    "yt_title": "Reportedly: the leak",
}
before = json.dumps(already, sort_keys=True)
pa.apply_rumor_hedging(already, "Sources say it leaked")
check(json.dumps(already, sort_keys=True) == before, "text that is already hedged is left alone")

clean = {"narration": {sid: "Confirmed fact." for sid in pa.SCENE_IDS}, "hook": "CONFIRMED LAUNCH"}
check(not pa.apply_rumor_hedging(clean, "The product launched today")["detected"], "confirmed posts are not hedged")

print("6. props.json matches the NewsShortProps type")
tsx = (ROOT / "src" / "NewsShort.tsx").read_text(encoding="utf-8")
block = re.search(r"export type NewsShortProps = \{(.*?)\n\};", tsx, re.S)
props = json.loads((ROOT / "src" / "props.json").read_text(encoding="utf-8"))
if not block:
    check(False, "NewsShortProps could be parsed")
else:
    required = [
        match.group(1)
        for match in (re.match(r"^(\w+)\??:", line.strip()) for line in block.group(1).splitlines())
        if match
    ]
    check(bool(required), "NewsShortProps could be parsed")
    missing = [key for key in required if key not in props]
    check(not missing, f"every prop key is present in src/props.json (missing: {missing or 'none'})")
    check("rumorHedged" in props, "src/props.json carries rumorHedged")

print("7. The npm install-script allowlist is committed")
package = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
allowed = package.get("allowScripts") or {}
check(bool(allowed), "package.json has an allowScripts entry")
check(any(key.startswith("esbuild@") and value is True for key, value in allowed.items()), "esbuild is allowlisted")

print("8. Job metadata and supplied-hero handoff")
metadata_script = {
    "hook": "A VERIFIED AI LAUNCH",
    "yt_description": "A concise summary.\nSource: @captured on X #ignored",
    "hashtags": ["#AI", "#Tech", "#News", "#Shorts"],
}
description = pa.build_youtube_description(metadata_script)
check("Source: @captured on X" in description, "the captured source credit is retained")
check(description.endswith("\n#Shorts\n"), "the description ends with Shorts")
check(len(re.findall(r"#\w+", description)) == 6, "five hashtags plus Shorts are emitted")
check("#ignored" not in description, "body hashtags cannot bypass the metadata contract")
long_description = pa.build_youtube_description({"hook": "HOOK", "yt_description": "x" * 6000})
check(len(long_description) <= 4500, "the YouTube description is capped at 4500 characters")

with tempfile.TemporaryDirectory() as temp_dir:
    job = Path(temp_dir) / "job"
    public = Path(temp_dir) / "public"
    job.mkdir()
    (job / "hero.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"test-image")
    original_job, original_public = pa.JOB_DIR, pa.PUBLIC
    original_generator = pa.generate_hero
    try:
        pa.JOB_DIR, pa.PUBLIC = job, public
        def forbidden_cloudflare(_prompt):
            raise AssertionError("job mode called Cloudflare")
        pa.generate_hero = forbidden_cloudflare
        check(pa.prepare_hero("unused") == "hero.png", "the supplied job hero is selected")
        check((public / "hero.png").is_file(), "the supplied hero is copied into Remotion public assets")
    finally:
        pa.JOB_DIR, pa.PUBLIC = original_job, original_public
        pa.generate_hero = original_generator

print()
if FAILURES:
    print(f"FAILED: {len(FAILURES)} of {CHECKS} checks")
    for item in FAILURES:
        print(f"  - {item}")
    sys.exit(1)
print(f"OK: {CHECKS} checks passed")
sys.exit(0)
