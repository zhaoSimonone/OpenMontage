import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "video-sticker-restore/scripts/verify_restore.py"


class VerifyWindow(unittest.TestCase):
    def test_delayed_long_window_and_bad_removal(self):
        with tempfile.TemporaryDirectory() as tmp:
            def make(name, last):
                args = ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                        "color=black:s=96x96:r=30:d=9", "-f", "lavfi", "-i", "sine=d=9"]
                if last:
                    args += ["-vf", f"drawbox=x=16:y=16:w=48:h=48:color=white:t=fill:enable='between(n,3,{last})'"]
                subprocess.run(args + ["-crf", "0", name], cwd=tmp, check=True)
            make("base.mp4", 0)
            make("out.mp4", 250)
            def verify(first, last):
                return subprocess.run([sys.executable, str(SCRIPT), "--base", "base.mp4",
                    "--ref", "base.mp4", "--final", "out.mp4", "--region", "16,16,48,48",
                    "--overlay-first-frame", str(first), "--overlay-last-frame", str(last),
                    "--max-decode-frames", "270", "--expect-frames", "270"],
                    cwd=tmp, capture_output=True, text=True)
            good = verify(3, 250)
            self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
            self.assertNotIn("WARN", good.stdout)
            self.assertIn("FAIL", verify(3, 249).stdout)
            self.assertIn("FAIL", verify(0, 250).stdout)
            self.assertIn("FAIL", verify(3, 269).stdout)
