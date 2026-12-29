#!/usr/bin/env python3
"""
b2b_video_specs.py — Zero-dependency MIT CLI for B2B web video bitrate budgets & encoding checks.
Source & benchmarks: https://ccdev.uk/
Note: Preset `crf` values are reference recommendations for CRF-mode encodes (this CLI emits CBR/VBR bitrate-cap commands).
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
MIN_VIDEO_KBPS = 250
SHELL_METACHARS_RE = re.compile(r"(?:[;&|`<>]|\$\(|\x00|\r|\n)")
SAFE_FFMPEG_PATHS = {
    "ffmpeg",
    "ffmpeg.exe",
    "/usr/bin/ffmpeg",
    "/usr/local/bin/ffmpeg",
    "/opt/homebrew/bin/ffmpeg",
}
BOOL_FLAGS = {
    "-y",
    "-n",
    "-an",
    "-vn",
    "-sn",
    "-dn",
    "-nostdin",
    "-hide_banner",
    "-stats",
    "-nostats",
    "-shortest",
    "-copyts",
    "-re",
}
MOVFLAGS_RE = re.compile(r"^(?:\+[a-z0-9_]+)+$")
VIDEO_CODEC_FLAG_RE = re.compile(r"^(?:-vcodec|-(?:c|codec)(?::v(?::\d+)?)?)$")
PIX_FMT_FLAG_RE = re.compile(r"^-pix_fmt(?::v(?::\d+)?)?$")


def calc_bitrate_budget(duration_sec: float, target_mb: float, audio_kbps: int = 128) -> dict:
    if isinstance(duration_sec, bool) or not isinstance(duration_sec, (int, float)):
        raise ValueError("duration_sec must be a finite number within [0.5, 3600]")
    if isinstance(target_mb, bool) or not isinstance(target_mb, (int, float)):
        raise ValueError("target_mb must be a finite number within [0.1, 500]")
    if not math.isfinite(duration_sec) or duration_sec < 0.5 or duration_sec > 3600:
        raise ValueError("duration_sec must be finite and within [0.5, 3600]")
    if not math.isfinite(target_mb) or target_mb < 0.1 or target_mb > 500:
        raise ValueError("target_mb must be finite and within [0.1, 500]")
    if isinstance(audio_kbps, bool) or not isinstance(audio_kbps, int) or audio_kbps < 0 or audio_kbps > 512:
        raise ValueError("audio_kbps must be an integer within [0, 512]")
    total_kbps = (target_mb * 8192.0) / duration_sec
    video_kbps = max(MIN_VIDEO_KBPS, min(MAX_VIDEO_KBPS, int(round(total_kbps - audio_kbps))))
    estimated_total_mb = ((MIN_VIDEO_KBPS + audio_kbps) * duration_sec) / 8192.0
    budget_feasible = estimated_total_mb <= target_mb + 1e-9
    out = {
        "duration_sec": round(duration_sec, 2),
        "target_mb": round(target_mb, 2),
        "audio_kbps": audio_kbps,
        "recommended_video_kbps": video_kbps,
        "maxrate_kbps": int(round(video_kbps * 1.25)),
        "bufsize_kbps": int(round(video_kbps * 2.0)),
        "budget_feasible": budget_feasible,
        "min_possible_mb": round(estimated_total_mb, 3),
    }
    if not budget_feasible:
        out["warning"] = (
            f"Target {target_mb} MB is below floor bitrate ({MIN_VIDEO_KBPS} kbps video + {audio_kbps} kbps audio "
            f"implies ~{estimated_total_mb:.2f} MB over {duration_sec}s)."
        )
    return out


def _parse_ffmpeg_tokens(cmd_text: str) -> tuple[bool, list[str], dict[str, str], list[str]]:
    s = str(cmd_text or "")
    if not s.strip() or SHELL_METACHARS_RE.search(s):
        return False, [], {}, []
    try:
        tokens = shlex.split(s.strip())
    except ValueError:
        return False, [], {}, []
    if len(tokens) < 4:
        return False, [], {}, []
    exe_raw = tokens[0].strip().strip('"\'')
    if exe_raw.lower() not in SAFE_FFMPEG_PATHS:
        return False, [], {}, []

    # First pass: locate the last `-i <input>` pair so output encoding flags must follow all inputs.
    last_input_end = -1
    has_input = False
    i = 1
    n = len(tokens)
    while i < n:
        low = tokens[i].lower()
        if low.startswith("-") and low != "-":
            if low in BOOL_FLAGS:
                i += 1
                continue
            if i + 1 >= n:
                return False, tokens, {}, []
            if low == "-i":
                has_input = True
                last_input_end = i + 2
            i += 2
        else:
            i += 1

    if not has_input:
        return False, tokens, {}, []

    flags: dict[str, str] = {}
    positionals: list[str] = []
    i = last_input_end
    while i < n:
        tok = tokens[i]
        low = tok.lower()
        if low.startswith("-") and low != "-":
            if low in BOOL_FLAGS:
                flags[low] = "1"
                i += 1
                continue
            if i + 1 >= n:
                return False, tokens, flags, positionals
            val = tokens[i + 1].lower()
            if VIDEO_CODEC_FLAG_RE.fullmatch(low):
                flags["video_codec"] = val
            elif PIX_FMT_FLAG_RE.fullmatch(low):
                flags["pix_fmt"] = val
            elif low == "-colorspace":
                flags["colorspace"] = val
            elif low == "-color_primaries":
                flags["color_primaries"] = val
            elif low == "-color_trc":
                flags["color_trc"] = val
            elif low == "-movflags":
                flags["movflags"] = val
            i += 2
        else:
            positionals.append(tok)
            i += 1

    return True, tokens, flags, positionals


def audit_ffmpeg_flags(cmd_text: str) -> dict:
    is_ffmpeg, tokens, flags, positionals = _parse_ffmpeg_tokens(cmd_text)
    has_output = (
        is_ffmpeg
        and len(positionals) >= 1
        and not tokens[-1].startswith("-")
        and tokens[-1] == positionals[-1]
        and bool(positionals[-1].strip())
    )
    movflags_val = flags.get("movflags", "")
    has_faststart = (
        is_ffmpeg
        and bool(MOVFLAGS_RE.fullmatch(movflags_val))
        and "faststart" in movflags_val.split("+")[1:]
    )
    colorspace_ok = flags.get("colorspace") == "bt709"
    primaries_ok = "color_primaries" not in flags or flags["color_primaries"] == "bt709"
    trc_ok = "color_trc" not in flags or flags["color_trc"] == "bt709"

    checks = {
        "is_ffmpeg_cmd": is_ffmpeg,
        "has_output_file": has_output,
        "has_libx264": is_ffmpeg and flags.get("video_codec") == "libx264",
        "has_yuv420p": is_ffmpeg and flags.get("pix_fmt") == "yuv420p",
        "has_bt709": is_ffmpeg and colorspace_ok and primaries_ok and trc_ok,
        "has_faststart": has_faststart,
    }
    return {"ok": all(checks.values()), "checks": checks}


def run_self_test() -> int:
    b = calc_bitrate_budget(12.0, 10.0, 128)
    assert 5000 < b["recommended_video_kbps"] <= MAX_VIDEO_KBPS and b["budget_feasible"] is True
    b_min = calc_bitrate_budget(0.5, 500.0, 128)
    assert b_min["recommended_video_kbps"] == MAX_VIDEO_KBPS
    b_inf = calc_bitrate_budget(3600.0, 0.1, 128)
    assert b_inf["budget_feasible"] is False and "warning" in b_inf
    good = audit_ffmpeg_flags("ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -color_primaries bt709 -color_trc bt709 -movflags +faststart out.mp4")
    assert good["ok"] is True
    bad = audit_ffmpeg_flags("ffmpeg -i a.mov out.mp4")
    assert bad["ok"] is False
    spoof = audit_ffmpeg_flags("echo -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4")
    assert spoof["ok"] is False and spoof["checks"]["is_ffmpeg_cmd"] is False
    chained = audit_ffmpeg_flags("ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4; rm -rf /")
    assert chained["ok"] is False
    for bypass in (
        "ffmpeg -i a.mov -metadata -c:v libx264 -metadata -pix_fmt yuv420p -metadata -colorspace bt709 -metadata -movflags +faststart out.mp4",
        "ffmpeg -i a.mov -c:v libx264 -c:v libx265 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4",
        "ffmpeg -i a.mov -c:v libx264 -c:v:0 libx265 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4",
        "ffmpeg -i a.mov -c:v libx264 -c copy -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4",
        "ffmpeg -i a.mov -c:v libx264 -codec libx265 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4",
        "ffmpeg -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart -i a.mov out.mp4",
        "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -pix_fmt:v yuv444p -colorspace bt709 -movflags +faststart out.mp4",
        "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4 > /tmp/x",
        "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart_fake out.mp4",
        "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags not+faststart out.mp4",
        "ffmpeg -i <(cat a.mov) -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4",
        "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4\x00evil",
        "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart",
        "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -color_trc bt709 -movflags +faststart out.mp4",
        "/tmp/evil/ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4",
    ):
        assert audit_ffmpeg_flags(bypass)["ok"] is False, f"Bypass slipped through: {bypass}"
    for bad_args in (
        (True, 10.0),
        (10.0, True),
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
    audio_kbps = int(pr["audio_kbps"])
    try:
        budget = calc_bitrate_budget(dur, tmb, audio_kbps)
    except ValueError as ex:
        print(f"Invalid input: {ex}", file=sys.stderr)
        return 2
    audio_part = f"-c:a aac -b:a {audio_kbps}k" if audio_kbps > 0 else "-an"
    cmd = (
        f"ffmpeg -i master.mov -vf scale={pr['width']}:{pr['height']} -r {pr['fps']} "
        f"-c:v libx264 -b:v {budget['recommended_video_kbps']}k -maxrate {budget['maxrate_kbps']}k "
        f"-bufsize {budget['bufsize_kbps']}k -pix_fmt yuv420p "
        f"-colorspace bt709 -color_primaries bt709 -color_trc bt709 "
        f"-movflags +faststart {audio_part} {args.preset}.mp4"
    )
    print(json.dumps({"preset": args.preset, **budget, "ffmpeg": cmd}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
