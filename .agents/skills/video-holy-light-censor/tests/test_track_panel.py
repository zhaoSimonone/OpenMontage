import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

import cv2
import numpy as np

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
spec = importlib.util.spec_from_file_location('track_panel', SCRIPTS / 'track_panel.py')
tracker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tracker)
spec2 = importlib.util.spec_from_file_location('blur_censor', SCRIPTS / 'blur_censor.py')
import sys
sys.path.insert(0, str(SCRIPTS))
censor = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(censor)


class PanelTests(unittest.TestCase):
    def video(self, path, lost=False):
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 10, (100, 100))
        self.assertTrue(writer.isOpened())
        for i in range(4):
            frame = np.zeros((100, 100, 3), np.uint8)
            if not (lost and i == 2):
                frame[20:90, 20+i*2:60+i*2] = (100, 140, 180)
            writer.write(frame)
        writer.release()

    def run_track(self, directory, lost=False):
        video = directory / 'source.avi'; self.video(video, lost)
        output = directory / 'track.json'; evidence = directory / 'evidence'
        result = tracker.main(['--input', str(video), '--output', str(output), '--evidence', str(evidence),
            '--start-frame', '1', '--end-frame', '4', '--roi', '0,0,100,100',
            '--hsv-low', '0,20,50', '--hsv-high', '40,255,255', '--kernel', '3,3',
            '--min-bottom', '70', '--row-min', '10', '--sample-offset', '10', '--light-offset', '0,10',
            '--radius', '8,9', '--smooth', '1'])
        return result, output, evidence

    def test_relative_rows_and_consumer_compatibility(self):
        with tempfile.TemporaryDirectory() as d:
            result, output, evidence = self.run_track(Path(d))
            self.assertEqual(result, 0)
            rows = json.loads(output.read_text())
            self.assertEqual([r[0] for r in rows], [0, 1, 2])
            self.assertEqual(len(censor.load_track_file(str(output), 3)), 3)
            self.assertGreater(rows[2][1], rows[0][1])
            self.assertEqual(json.loads((evidence / 'report.json').read_text())['status'], 'ok')
            self.assertEqual(len(list(evidence.glob('*.png'))), 3)

    def test_loss_is_reported_without_track(self):
        with tempfile.TemporaryDirectory() as d:
            result, output, evidence = self.run_track(Path(d), True)
            self.assertEqual(result, 1)
            self.assertFalse(output.exists())
            report = json.loads((evidence / 'report.json').read_text())
            self.assertIn('frame 2', report['error'])
            self.assertTrue((evidence / '000002_failure.png').exists())


if __name__ == '__main__':
    unittest.main()
