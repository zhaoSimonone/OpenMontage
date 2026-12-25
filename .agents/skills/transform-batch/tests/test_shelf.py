import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

script = Path(__file__).resolve().parents[1] / 'scripts' / 'batch_shelf.py'
spec = importlib.util.spec_from_file_location('batch_shelf', script)
shelf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shelf)


class ShelfTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.folder = self.root / 'source'
        self.folder.mkdir()
        self.final = self.folder / 'final.mp4'
        self.compare = self.folder / '对比_final.mp4'
        self.final.write_bytes(b'final')
        self.compare.write_bytes(b'compare')
        self.batch = self.root / '_batch'
        (self.batch / 'one').mkdir(parents=True)
        self.job = {'job_id': 'one', 'status': 'delivered', 'folder': str(self.folder), 'delivered': [str(self.final), str(self.compare)], 'review': {'pass': True, 'sha256': shelf.digest(self.final), 'compare_sha256': shelf.digest(self.compare)}, 'visual': {'sha256': shelf.digest(self.final)}}
        self.job['review']['cut_audit'] = {'paired_pages': ['paired_00000.jpg']}
        self.job['visual'].update(original_cuts_checked=True, blue_returns_checked=True, cut_notes='checked')
        self.meta = {'name': '红色裙装', 'folder': '我的创作', 'tags': ['穿搭', '红裙', '变装'], 'characterName': '角色'}
        self.save()

    def save(self):
        (self.batch / 'one' / 'job.json').write_text(json.dumps(self.job))
        (self.batch / 'upload_manifest.json').write_text(json.dumps({'items': [{'path': str(self.final), **self.meta}]}))

    def test_offline_and_guards(self):
        self.assertEqual(shelf.main(['--root', str(self.root), '--job', 'one']), 0)
        for section, key, value in [('visual', 'blue_returns_checked', False), ('visual', 'original_cuts_checked', False), ('review', 'pass', 1), ('review', 'sha256', 'bad'), ('review', 'compare_sha256', 'bad'), ('visual', 'sha256', 'bad')]:
            old = self.job[section][key]
            self.job[section][key] = value
            self.save()
            with self.assertRaises(ValueError): shelf.validate(self.root, 'one')
            self.job[section][key] = old
        self.job['delivered'].reverse(); self.save()
        with self.assertRaises(ValueError): shelf.validate(self.root, 'one')

    def test_metadata(self):
        for key, invalid in [('name', 'a.b'), ('name', 'x' * 33), ('tags', ['a', 'b']), ('characterName', '')]:
            old = self.meta[key]; self.meta[key] = invalid; self.save()
            with self.assertRaises(ValueError): shelf.validate(self.root, 'one')
            self.meta[key] = old

    def test_mock_upload_receipt_and_duplicate(self):
        class Client:
            def ensure_login(self): pass
            def find_existing(self, hashes): return {}
            def list_assets(self, **kwargs): return []
            def upload(self, path, meta): return {'id': 'remote'}
            def get_asset(self, id):
                return {'id': id, **self_meta, 'sha256': sha, 'sizeBytes': self_size}
        self_meta, sha, self_size = self.meta, shelf.digest(self.final), self.final.stat().st_size
        args = shelf.validate(self.root, 'one')
        (self.batch / 'uploaded_assets.json').write_text(json.dumps({'assets': [{'job_id': 'other'}]}))
        with patch.object(shelf, 'duration', return_value=10):
            receipt = shelf.upload(self.root, 'one', *args, Client())
        self.assertEqual(receipt['sha256'], sha)
        self.assertEqual(len(shelf.read(self.batch / 'uploaded_assets.json')['assets']), 2)
        class Duplicate(Client):
            def find_existing(self, hashes): return {sha: {'id': 'existing'}}
        with self.assertRaises(ValueError): shelf.upload(self.root, 'one', *args, Duplicate())

    def test_visual_duplicate_stops_before_upload(self):
        class Client:
            uploaded = False
            def ensure_login(self): pass
            def find_existing(self, hashes): return {}
            def list_assets(self, **kwargs):
                return [{'id': 'candidate', 'characterName': '角色', 'durationSeconds': 10, 'contentType': 'video/mp4'}]
            def download_url(self, asset_id): return ('mock', None)
            def download(self, url, dest): dest.write_bytes(b'mock')
            def upload(self, *args): self.uploaded = True
        client = Client()
        same = [bytes([40]) * 4096]
        with patch.object(shelf, 'duration', return_value=10), patch.object(shelf, 'frames', return_value=same):
            with self.assertRaisesRegex(ValueError, 'near duplicate'):
                shelf.upload(self.root, 'one', *shelf.validate(self.root, 'one'), client)
        self.assertFalse(client.uploaded)
        self.assertFalse((self.batch / 'uploaded_assets.json').exists())

    def test_mad_and_remote_readback(self):
        a = [bytes([10]) * 4096, bytes([20]) * 4096]
        self.assertEqual(shelf.mad(a, a), 0)
        self.assertEqual(shelf.mad(a, [bytes([14]) * 4096, bytes([24]) * 4096]), 4)
        asset = {'id': 'id', **self.meta, 'sha256': 'h', 'sizeBytes': 5}
        shelf.verify(asset, self.meta, 'h', 5)
        asset['characterName'] = 'other'
        with self.assertRaises(ValueError): shelf.verify(asset, self.meta, 'h', 5)

if __name__ == '__main__': unittest.main()
