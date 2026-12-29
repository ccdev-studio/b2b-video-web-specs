#!/usr/bin/env python3
"""
b2b_video_specs.py — Zero-dependency MIT CLI for B2B web video bitrate budgets & encoding checks.
Source & benchmarks: https://ccdev.uk/
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shlex
import sys
from pathlib import Path

PRESETS_PATH = Path(__file__).with_name("presets.json")
MAX_VIDEO_KBPS = 100000
SHELL_METACHARS_RE = re.compile(r"(?:[;&|`]|\$\(|\r|\n)")


def calc_bitrate_budget(duration_sec: float, target_mb: float, audio_kbps: int = 128) -> dict:
    if not math.isfinite(duration_sec) or duration_sec < 0.5 or duration_sec > 3600:
        raise ValueError("duration_sec must be finite and within [0.5, 3600]")
    if not math.isfinite(target_mb) or target_mb < 0.1 or target_mb > 500:
        raise ValueError("target_mb must be finite and within [0.1, 500]")
    if not isinstance(audio_kbps, int) or isinstance(audio_kbps, bool) or audio_kbps < 0 or audio_kbps > 512:
        raise ValueError("audio_kbps must be an integer within [0, 512]")
    total_kbps = (target_mb * 8192.0) / duration_sec
    video_kbps = max(250, min(MAX_VIDEO_KBPS, int(round(total_kbps - audio_kbps))))
    return {
        "duration_sec": round(duration_sec, 2),
        "target_mb": round(target_mb, 2),
        "audio_kbps": audio_kbps,
        "recommended_video_kbps": video_kbps,
        "maxrate_kbps": int(round(video_kbps * 1.25)),
        "bufsize_kbps": int(round(video_kbps * 2.0)),
    }


def _is_ffmpeg_invocation(cmd_text: str) -> bool:
    s = str(cmd_text or "").strip()
    if not s or SHELL_METACHARS_RE.search(s):
        return False
    try:
        tokens = shlex.split(s)
    except ValueError:
        return False
    if len(tokens) < 4:
        return False
    exe = Path(tokens[0].strip().strip('"\'')).name.lower()
    if exe not in {"ffmpeg", "ffmpeg.exe"}:
        return False
    if "-i" not in tokens[1:]:
        return False
    return True


def audit_ffmpeg_flags(cmd_text: str) -> dict:
    is_ffmpeg = _is_ffmpeg_invocation(cmd_text)
    tokens: list[str] = []
    if is_ffmpeg:
        try:
            tokens = [t.lower() for t in shlex.split(cmd_text)]
        except ValueError:
            tokens = []
    def _has_flag_val(flags: tuple[str, ...], val: str) -> bool:
        for i, tok in enumerate(tokens[:-1]):
            if tok in flags and tokens[i + 1] == val:
                return True
        return False

    checks = {
        "is_ffmpeg_cmd": is_ffmpeg,
        "has_libx264": is_ffmpeg and _has_flag_val(("-c:v", "-vcodec", "-codec:v"), "libx264"),
        "has_yuv420p": is_ffmpeg and _has_flag_val(("-pix_fmt",), "yuv420p"),
        "has_bt709": is_ffmpeg and _has_flag_val(("-colorspace", "-color_primaries", "-color_trc"), "bt709"),
        "has_faststart": is_ffmpeg and any(
            tokens[i] == "-movflags" and "+faststart" in tokens[i + 1]
            for i in range(len(tokens) - 1)
        ),
    }
    return {"ok": all(checks.values()), "checks": checks}


def run_self_test() -> int:
    b = calc_bitrate_budget(12.0, 10.0, 128)
    assert 5000 < b["recommended_video_kbps"] <= MAX_VIDEO_KBPS
    b_min = calc_bitrate_budget(0.5, 500.0, 128)
    assert b_min["recommended_video_kbps"] == MAX_VIDEO_KBPS
    good = audit_ffmpeg_flags("ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4")
    assert good["ok"] is True
    bad = audit_ffmpeg_flags("ffmpeg -i a.mov out.mp4")
    assert bad["ok"] is False
    spoof = audit_ffmpeg_flags("echo -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4")
    assert spoof["ok"] is False and spoof["checks"]["is_ffmpeg_cmd"] is False
    chained = audit_ffmpeg_flags("ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4; rm -rf /")
    assert chained["ok"] is False
    for bad_args in (
        (0, 10.0),
        (0.49, 10.0),
        (-5, 10.0),
        (3601, 10.0),
        (float("nan"), 10.0),
        (float("inf"), 10.0),
        (10, 0.05),
        (10, -2.0),
        (10, 500.1),
        (10, 1e12),
    ):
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
