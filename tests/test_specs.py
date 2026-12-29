import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import b2b_video_specs as mod


class TestB2BVideoSpecs(unittest.TestCase):
    def test_valid_budget_and_boundaries(self) -> None:
        res = mod.calc_bitrate_budget(12.0, 10.0, 128)
        self.assertGreater(res["recommended_video_kbps"], 5000)
        self.assertLessEqual(res["recommended_video_kbps"], mod.MAX_VIDEO_KBPS)
        self.assertTrue(res["budget_feasible"])
        # Boundary lower duration and upper target_mb cap video bitrate cleanly
        edge = mod.calc_bitrate_budget(0.5, 500.0, 128)
        self.assertEqual(edge["recommended_video_kbps"], mod.MAX_VIDEO_KBPS)
        low = mod.calc_bitrate_budget(3600.0, 0.1, 0)
        self.assertEqual(low["recommended_video_kbps"], 250)
        self.assertFalse(low["budget_feasible"])
        self.assertIn("warning", low)

    def test_rejects_bool_out_of_bounds_and_non_finite(self) -> None:
        for dur, mb, ak in [
            (True, 10.0, 128),
            (False, 10.0, 128),
            (10.0, True, 128),
            (10.0, False, 128),
            (10.0, 10.0, True),
            (0.0, 10.0, 128),
            (0.49, 10.0, 128),
            (-1.0, 10.0, 128),
            (3601.0, 10.0, 128),
            (float("nan"), 10.0, 128),
            (float("inf"), 10.0, 128),
            (10.0, 0.05, 128),
            (10.0, -5.0, 128),
            (10.0, 500.1, 128),
            (10.0, float("inf"), 128),
            (10.0, 10.0, -1),
            (10.0, 10.0, 600),
        ]:
            with self.assertRaises(ValueError):
                mod.calc_bitrate_budget(dur, mb, ak)

    def test_audit_ffmpeg_flags_strict_invocation_and_bypasses(self) -> None:
        ok_cmd = "ffmpeg -i master.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -color_primaries bt709 -color_trc bt709 -movflags +faststart out.mp4"
        self.assertTrue(mod.audit_ffmpeg_flags(ok_cmd)["ok"])

        ok_multi_mov = "ffmpeg -i master.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +frag_keyframe+faststart -an out.mp4"
        self.assertTrue(mod.audit_ffmpeg_flags(ok_multi_mov)["ok"])

        spoof = "echo -i master.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4"
        res_spoof = mod.audit_ffmpeg_flags(spoof)
        self.assertFalse(res_spoof["ok"])
        self.assertFalse(res_spoof["checks"]["is_ffmpeg_cmd"])

        bare_echo = "echo libx264 yuv420p bt709 +faststart"
        self.assertFalse(mod.audit_ffmpeg_flags(bare_echo)["ok"])

        chained = ok_cmd + " && echo pwned"
        self.assertFalse(mod.audit_ffmpeg_flags(chained)["ok"])

        bypasses = [
            "ffmpeg -i a.mov -metadata -c:v libx264 -metadata -pix_fmt yuv420p -metadata -colorspace bt709 -metadata -movflags +faststart out.mp4",
            "ffmpeg -i a.mov -c:v libx264 -c:v libx265 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4",
            "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart_fake out.mp4",
            "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags not+faststart out.mp4",
            "ffmpeg -i <(cat a.mov) -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4",
            "ffmpeg -i >(cat) -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4",
            "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4\x00evil",
            "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart",
            "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -color_trc bt709 -movflags +faststart out.mp4",
            "ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -color_trc smpte170m -movflags +faststart out.mp4",
            "/tmp/evil/ffmpeg -i a.mov -c:v libx264 -pix_fmt yuv420p -colorspace bt709 -movflags +faststart out.mp4",
        ]
        for bcmd in bypasses:
            with self.subTest(cmd=bcmd):
                self.assertFalse(mod.audit_ffmpeg_flags(bcmd)["ok"])

    def test_infeasible_warning_and_zero_audio_flag(self) -> None:
        inf = mod.calc_bitrate_budget(60.0, 1.0, 160)
        self.assertFalse(inf["budget_feasible"])
        self.assertGreater(inf["min_possible_mb"], 2.9)
        self.assertIn("warning", inf)

    def test_cli_exit_codes(self) -> None:
        script = str(ROOT / "b2b_video_specs.py")
        p_ok = subprocess.run([sys.executable, script, "--preset", "saas_hero_16x9", "--duration", "12", "--target-mb", "10"], capture_output=True, text=True)
        self.assertEqual(p_ok.returncode, 0)
        payload = json.loads(p_ok.stdout)
        self.assertEqual(payload["preset"], "saas_hero_16x9")
        self.assertIn("-color_primaries bt709 -color_trc bt709", payload["ffmpeg"])
        self.assertTrue(mod.audit_ffmpeg_flags(payload["ffmpeg"])["ok"])

        p_bad_dur = subprocess.run([sys.executable, script, "--duration", "0.1"], capture_output=True, text=True)
        self.assertEqual(p_bad_dur.returncode, 2)

        p_bad_mb = subprocess.run([sys.executable, script, "--target-mb", "600"], capture_output=True, text=True)
        self.assertEqual(p_bad_mb.returncode, 2)

        p_echo = subprocess.run([sys.executable, script, "--check-cmd", "echo libx264 yuv420p bt709 +faststart"], capture_output=True, text=True)
        self.assertEqual(p_echo.returncode, 1)

        p_self = subprocess.run([sys.executable, script, "--self-test"], capture_output=True, text=True)
        self.assertEqual(p_self.returncode, 0)


if __name__ == "__main__":
    unittest.main()
