import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

S = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(S))
from batch_timeline import timeline
from batch_review import review_job
from batch_deliver import deliver
from batch_render import render_job
from batch_mark_done import eligible
from batch_plan import merge, validate, to_spec
from batch_board import apply_decisions
from om_batch_common import FFMPEG, probe, save_job, load_job


def item(path, role, fps=30, frames=11):
    return dict(path=path, role=role, probe=dict(video=dict(fps=fps, frames=frames)))


class PipelineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.job = {"job_id": "one", "inputs": [item("o", "original"), item("g", "generated", 24)]}
        self.spec = dict(base="o", recipe="segments", segments=[
            dict(source="g", start=1, count=6), dict(source="o", start=6, count=5)])

    def test_derived_requires_evidence_and_never_promotes_original(self):
        self.job["inputs"][1]["role"] = "derived"
        with self.assertRaises(ValueError):
            timeline(self.job, self.spec)
        self.spec["verified_generated"] = {"g": "核对生成记录与首中尾画面，均为蓝发"}
        timeline(self.job, to_spec(self.spec))
        timeline(self.job, self.spec)
        for invalid in ({"g": " "}, {"o": "原片"}, {"other": "跨任务"}):
            self.spec["verified_generated"] = invalid
            with self.assertRaises(ValueError):
                timeline(self.job, self.spec)

    def test_retime(self):
        seg = self.spec["segments"][0]
        seg.update(source_count=3, retime_reason="对齐倒计时结束")
        self.assertEqual(timeline(self.job, to_spec(self.spec))[0][2], [1, 1, 2, 2, 3, 3])
        for length, reason in [(1, "慢放"), (3, ""), (300, "越界")]:
            seg.update(source_count=length, retime_reason=reason)
            with self.assertRaises(ValueError):
                timeline(self.job, self.spec)

    def test_half_and_rate(self):
        self.assertEqual(timeline(self.job, self.spec)[0][2], [1, 1, 2, 3, 4, 5])
        self.spec["segments"][0]["count"] = 5
        self.spec["segments"][1].update(start=5, count=6)
        with self.assertRaisesRegex(ValueError, "前半段"):
            timeline(self.job, self.spec)

    def test_reuse_and_single_flash(self):
        self.spec["segments"][1].update(source="g", start=2)
        with self.assertRaisesRegex(ValueError, "reuse_reason"):
            timeline(self.job, self.spec)
        self.spec["segments"][1]["reuse_reason"] = "回用经授权"
        timeline(self.job, self.spec)
        self.spec["exclude_frames"] = {"g": [[4, 5]]}
        with self.assertRaisesRegex(ValueError, "禁用"):
            timeline(self.job, self.spec)

    def test_reject_unsafe_merge(self):
        save_job(self.root, dict(self.job, spec=dict(approved=True)))
        for extra in [[], ["--job", "one", "--job", "two"]]:
            p = subprocess.run([sys.executable, str(S / "batch_plan.py"), "--root", str(self.root),
                                *extra], capture_output=True)
            self.assertNotEqual(p.returncode, 0)
        self.assertTrue(load_job(self.root, "one")["spec"]["approved"])

    def test_end_to_end(self):
        folder = self.root / "one"
        folder.mkdir()
        inputs = []
        for role, fps, color in [("original", 30, "red"), ("generated", 24, "blue")]:
            path = folder / (role + ".mp4")
            subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i",
                            f"color={color}:s=144x256:r={fps}:duration=1", "-f", "lavfi",
                            "-i", "sine=duration=1.12", "-c:v", "libx264", "-c:a", "aac",
                            "-output_ts_offset", "0.1", str(path)], check=True)
            inputs.append(dict(path=str(path), role=role, probe=probe(path, count_frames=True)))
        o, g = [i["path"] for i in inputs]
        job = dict(job_id="one", folder=str(folder), inputs=inputs, steps=[])
        plan = dict(headline="test", task_type=4, variant="front", recipe="segments",
                    base=o, authored_by="test", steps_human=["test"], decisions=[],
                    segments=[dict(source=g, start=0, count=10), dict(source=g, start=10, count=7),
                              dict(source=o, start=17, count=13)])
        self.assertEqual(validate(self.root, job, plan, {}), [])
        merge(self.root, job, plan)
        self.assertFalse(render_job(self.root, job, False, False))
        apply_decisions(self.root, {"one": dict(approve=True, answers={})})
        job = load_job(self.root, "one")
        with patch("batch_render.VPY", sys.executable):
            self.assertTrue(render_job(self.root, job, True, False))
            self.assertFalse((self.root / "_batch/one/out").exists())
            job = load_job(self.root, "one")
            self.assertTrue(render_job(self.root, job, False, False))
            self.assertTrue(render_job(self.root, job, False, False))
        self.assertEqual(len(list(folder.iterdir())), 2)
        res = review_job(self.root, job)
        self.assertTrue(res["pass"], res["checks"])
        with self.assertRaises(ValueError):
            deliver(self.root, job, "stale", "test")
        paths = deliver(self.root, job, res["sha256"], "test")
        self.assertEqual(deliver(self.root, job, res["sha256"], "test"), paths)
        with self.assertRaises(ValueError):
            eligible(self.root, job, {})
        Path(job["compare"]).write_bytes(b"partial")
        with self.assertRaises(ValueError):
            deliver(self.root, job, res["sha256"], "test")


if __name__ == "__main__":
    unittest.main()
