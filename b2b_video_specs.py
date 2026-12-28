#!/usr/bin/env python3
"""
b2b_video_specs.py — Zero-dependency MIT CLI for B2B web video bitrate budgets & encoding checks.
Source & benchmarks: https://ccdev.uk/
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

PRESETS_PATH = Path(__file__).with_name("presets.json")


def calc_bitrate_budget(duration_sec: float, target_mb: float, audio_kbps: int = 128) -> dict:
    if not math.isfinite(duration_sec) or duration_sec <= 0 or duration_sec > 3600:
        raise ValueError("duration_sec must be finite and within (0, 3600]")
    if not math.isfinite(target_mb) or target_mb <= 0.1 or target_mb > 5000:
        raise ValueError("target_mb must be finite and within (0.1, 5000]")
    if audio_kbps < 0 or audio_kbps > 512:
        raise ValueError("audio_kbps must be within [0, 512]")
    total_kbps = (target_mb * 8192.0) / duration_sec
    video_kbps = max(250, int(round(total_kbps - audio_kbps)))
    return {
        "duration_sec": round(duration_sec, 2),
        "target_mb": round(target_mb, 2),
        "audio_kbps": audio_kbps,
        "recommended_video_kbps": video_kbps,
        "maxrate_kbps": int(round(video_kbps * 1.25)),
        "bufsize_kbps": int(round(video_kbps * 2.0)),
    }


def audit_ffmpeg_flags(cmd_text: str) -> dict:
    low = cmd_text.lower()
    checks = {
        "has_libx264": "libx264" in low,
        "has_yuv420p": "yuv420p" in low,
        "has_bt709": "bt709" in low,
        "has_faststart": "+faststart" in low,
    }
    return {"ok": all(checks.values()), "checks": checks}


def run_self_test() -> int:
    b = calc_bitrate_budget(12.0, 10.0, 128)
    assert b["recommended_video_kbps"] > 5000
    good = audit_ffmpeg_flags("ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4")
    assert good["ok"] is True
    bad = audit_ffmpeg_flags("ffmpeg -i a.mov out.mp4")
    assert bad["ok"] is False
    for bad_args in ((0, 10.0), (-5, 10.0), (float("nan"), 10.0), (float("inf"), 10.0), (10, -2.0), (10, 1e12)):
        try:
            calc_bitrate_budget(bad_args[0], bad_args[1])
            raise AssertionError(f"Expected ValueError for {bad_args}")
        except ValueError:
            pass
    presets = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
    assert len(presets) >= 4
    print("B2B_VIDEO_SPECS_CLI_SELF_TEST_PASS")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Compute B2B web video bitrate budgets & audit FFmpeg flags.")
    ap.add_argument("--preset", type=str, default="saas_hero_16x9")
    ap.add_argument("--duration", type=float, default=None)
    ap.add_argument("--target-mb", type=float, default=None)
    ap.add_argument("--check-cmd", type=str, default=None)
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()

    if args.self_test:
        return run_self_test()
    if args.check_cmd is not None:
        res = audit_ffmpeg_flags(args.check_cmd)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1

    presets = json.loads(PRESETS_PATH.read_text(encoding="utf-8"))
    if args.preset not in presets:
        print(f"Unknown preset '{args.preset}'. Choices: {', '.join(sorted(presets))}", file=sys.stderr)
        return 2
    pr = presets[args.preset]
    dur = args.duration if args.duration is not None else float(pr["default_sec"])
    tmb = args.target_mb if args.target_mb is not None else float(pr["target_mb"])
    try:
        budget = calc_bitrate_budget(dur, tmb, int(pr["audio_kbps"]))
    except ValueError as ex:
        print(f"Invalid input: {ex}", file=sys.stderr)
        return 2
    cmd = (
        f"ffmpeg -i master.mov -vf scale={pr['width']}:{pr['height']} -r {pr['fps']} "
        f"-c:v libx264 -b:v {budget['recommended_video_kbps']}k -maxrate {budget['maxrate_kbps']}k "
        f"-bufsize {budget['bufsize_kbps']}k -pix_fmt yuv420p -colorspace bt709 "
        f"-movflags +faststart -c:a aac -b:a {pr['audio_kbps']}k {args.preset}.mp4"
    )
    print(json.dumps({"preset": args.preset, **budget, "ffmpeg": cmd}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
