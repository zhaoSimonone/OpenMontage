"""Offline integration checks for the comparison renderer (requires ffmpeg)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/batch_compare.py'


def run(*args):
    p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode:
        raise RuntimeError(f'{args}: {p.stdout} {p.stderr}')
    return p.stdout.strip()


def streams(path):
    data = json.loads(run('ffprobe', '-v', 'error', '-count_frames', '-show_streams', '-of', 'json', str(path)))
    return {s['codec_type']: s for s in data['streams']}


def audio_md5(path):
    return run('ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:a:0', '-f', 'md5', '-')


class CompareTest(unittest.TestCase):
    def test_offset_rate_audio_and_short_other_side(self):
        with tempfile.TemporaryDirectory() as temp:
            base, final, out = (Path(temp) / name for name in ('base.mp4', 'final.mp4', 'out.mp4'))
            run('ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=160x120:rate=25:duration=2',
                '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=44100:duration=2',
                '-c:v', 'libx264', '-c:a', 'aac', '-output_ts_offset', '2', str(base))
            run('ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=160x120:rate=30:duration=1',
                '-c:v', 'libx264', str(final))
            run(sys.executable, str(SCRIPT), '--base', str(base), '--final', str(final), '--out', str(out), '--preset', 'ultrafast')
            b, o = streams(base), streams(out)
            self.assertEqual(o['video']['nb_read_frames'], b['video']['nb_read_frames'])
            self.assertEqual(o['video']['r_frame_rate'], '25/1')
            self.assertAlmostEqual(float(o['video']['start_time']), float(b['video']['start_time']), places=3)
            self.assertAlmostEqual(float(o['audio']['start_time']), float(b['audio']['start_time']), places=3)
            self.assertEqual(audio_md5(base), audio_md5(out))

    def test_parameter_change_does_not_truncate(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for i, (size, color) in enumerate((('160x120', 'bt709'), ('128x96', 'smpte170m'))):
                run('ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'testsrc2=size={size}:rate=25:duration=1',
                    '-c:v', 'libx264', '-color_primaries', color, '-color_trc', color, '-colorspace', color,
                    '-f', 'mpegts', str(root / f'{i}.ts'))
            base = root / 'base.ts'
            base.write_bytes((root / '0.ts').read_bytes() + (root / '1.ts').read_bytes())
            out = root / 'out.mp4'
            run(sys.executable, str(SCRIPT), '--base', str(base), '--final', str(base), '--out', str(out), '--preset', 'ultrafast')
            self.assertEqual(streams(base)['video']['nb_read_frames'], streams(out)['video']['nb_read_frames'])


if __name__ == '__main__':
    unittest.main()
