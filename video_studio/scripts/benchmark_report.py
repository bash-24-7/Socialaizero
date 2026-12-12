#!/usr/bin/env python3
"""Write the Phase 2 benchmark from measured shell results; never fabricate data."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path


def env_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value) if value else None


def battery(path: Path | None) -> str:
    if path is None or not path.is_file():
        return "not captured"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        level = data.get("percentage", "unknown")
        temperature = data.get("temperature", "unknown")
        plugged = data.get("plugged", "unknown")
        return f"level={level}%; temperature={temperature} C; plugged={plugged}"
    except (OSError, ValueError):
        return "unreadable"


def main() -> None:
    results_path = Path(os.environ["BENCH_RESULTS"])
    output_path = Path(os.environ["BENCHMARK_FILE"])
    versions_path = Path(os.environ["BENCH_VERSIONS"])
    rows = []
    if results_path.is_file():
        for line in results_path.read_text(encoding="utf-8").splitlines():
            name, code, seconds, peak_kib, artifact = line.split("\t", 4)
            rows.append({
                "name": name,
                "code": int(code),
                "seconds": int(seconds),
                "peak_kib": int(peak_kib),
                "artifact": artifact,
            })
    versions = versions_path.read_text(encoding="utf-8") if versions_path.is_file() else "not captured"
    smoke_exit = int(os.environ.get("SMOKE_EXIT", "1"))
    fps = os.environ.get("REMOTION_FPS", "30")
    concurrency = os.environ.get("REMOTION_CONCURRENCY", "1")

    lines = [
        "# Phase 2 — Remotion Render Benchmark",
        "",
        f"Generated (UTC): {datetime.now(timezone.utc).isoformat()}",
        "",
        f"Overall status: **{'PASS' if smoke_exit == 0 else 'FAIL / INCOMPLETE'}** (exit {smoke_exit})",
        "",
        f"Requested render settings: **{fps} fps, concurrency {concurrency}**.",
        "The sample uses local silent audio and no asset/provider network calls.",
        "Peak RSS is the GNU `time -v` maximum resident set size for the measured process tree.",
        "",
        "## Versions",
        "",
        "```text",
        versions.rstrip(),
        "```",
        "",
        "## Battery",
        "",
        "| Point | Reading |",
        "|---|---|",
        f"| Before | {battery(env_path('BATTERY_BEFORE_FILE'))} |",
        f"| After | {battery(env_path('BATTERY_AFTER_FILE'))} |",
        "",
        "## Measured renders",
        "",
        "| Test | Exit | Wall seconds | Peak RSS MiB | Artifact |",
        "|---|---:|---:|---:|---|",
    ]
    if rows:
        for row in rows:
            peak_mib = row["peak_kib"] / 1024
            lines.append(
                f"| {row['name']} | {row['code']} | {row['seconds']} | {peak_mib:.1f} | `{row['artifact']}` |"
            )
    else:
        lines.append("| No completed measurement | 1 | 0 | 0.0 | none |")

    full = next((row for row in rows if row["name"] == "full_25s"), None)
    lines.extend(["", "## 25-second decision", ""])
    if full is None:
        lines.append("The full 25-second render did not produce a measurement; the phone toolchain is not proven.")
    elif full["code"] != 0:
        lines.append(f"The full render failed with exit {full['code']}; inspect the smoke logs before optimizing.")
    elif full["seconds"] > 1500 or full["peak_kib"] > 3 * 1024 * 1024:
        lines.append("**Threshold exceeded:** apply the cheapest option below, then repeat this benchmark.")
    else:
        lines.append("**Within budget:** no more than 25 minutes and no more than 3 GiB peak RSS.")

    lines.extend([
        "",
        "## Options when over budget",
        "",
        "Apply one option at a time, in this order, and rerun the same benchmark.",
        "",
        "| Preference | Option | Benefit | Quality / operational cost |",
        "|---:|---|---|---|",
        "| 1 | `REMOTION_CONCURRENCY=1` | Lowest simultaneous Chromium/render memory. | Slower; no intended visual-quality loss. |",
        "| 2 | `REMOTION_FPS=24` | Renders 20% fewer frames than 30 fps. | Slightly less smooth motion; still within the allowed post-validation rates. |",
        "| 3 | Render scale below 1 | Fewer pixels to composite and encode. | Lower effective resolution and caption sharpness; chosen dimensions must be recorded for Phase 4. |",
        "| 4 | Fewer effects | Reduce springs, wipes, shadows, and animated backgrounds. | Less visual polish; requires a reviewed composition change. |",
        "| 5 | Skip `loudnorm` | Avoid one audio-analysis/filtering pass. | Faster/lower audio-processing load; less consistent loudness. Do not ship clipped audio. |",
        "",
        "## Reproduce",
        "",
        "From Termux after setup: `bash video_studio/scripts/smoke_test.sh`.",
        "No final publication action is part of this benchmark.",
        "",
    ])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_name(output_path.name + ".tmp")
    temporary.write_text("\n".join(lines), encoding="utf-8")
    os.replace(temporary, output_path)


if __name__ == "__main__":
    main()
