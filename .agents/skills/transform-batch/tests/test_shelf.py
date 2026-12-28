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
        self.root = Path(self.tmp.name).resolve() / '20261218视频' / '素材' / '第一批' / 'batch'
        self.folder = self.root / 'source'
        self.folder.mkdir(parents=True)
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

    def test_batch_titles(self):
        title = '条纹T恤变装菱格女仆装'
        root = Path('/AIGC/1218视频/素材/第一批/jimeng')
        with patch.object(shelf, 'date', wraps=shelf.date) as clock:
            clock.today.return_value = shelf.date(2026, 12, 25)
            self.assertEqual(shelf.asset_name(root, title), '261218-1-' + title)
        self.assertEqual(shelf.asset_name(root, title, '251218-1-'), '251218-1-' + title)
        for batch, num in [('第三批', 3), ('第12批', 12), ('第二十一批', 21)]:
            raw = '蓝' * 31 + '🎥'
            path = Path('261218视频') / batch
            full = f'261218-{num}-' + raw
            self.assertEqual(shelf.asset_name(path, raw), full)
            self.assertEqual(shelf.asset_name(path, full), full)
        for name in ['261218-1-', '261218-1- 正文', '261218-1-' + '蓝'*33,
                     '261218-1-261218-1-正文', '261219-1-正文', '261218-2-正文',
                     '261218-0-正文', '261218-01-正文', '261218-1-文.字', '261218-1-文·字']:
            with self.subTest(name=name), self.assertRaises(ValueError):
                shelf.asset_name(self.root, name)

    def test_missing_path_and_invalid_dates(self):
        with self.assertRaises(ValueError):
            shelf.asset_name(Path('/tmp'), '原标题')
        for name in ['260229-1-正文', '261332-1-正文']:
            with self.assertRaises(ValueError):
                shelf.asset_name(Path('/tmp'), name)
        self.assertEqual(shelf.asset_name(Path('/tmp'), '原标题', '240229-1-'), '240229-1-原标题')
        self.assertEqual(shelf.asset_name(Path('/tmp'), '240229-1-原标题'), '240229-1-原标题')

    def test_mixed_manifest_year_is_stable(self):
        items = [{'name': '原标题'}, {'name': '251218-1-历史标题'}]
        for order in [items, items[::-1]]:
            self.assertEqual(shelf.manifest_prefix({'items': order}), '251218-1-')
        with self.assertRaises(ValueError):
            shelf.manifest_prefix({'items': items, 'batchPrefix': '261218-1-'})

    def test_replace_checks_name_before_post(self):
        client = unittest.mock.Mock()
        client.find_existing.return_value = {}
        client.get_asset.return_value = dict(self.meta, id='remote')
        (self.batch / 'uploaded_assets.json').write_text(json.dumps(
            {'assets': [{'job_id': 'one', 'id': 'remote'}]}))
        with self.assertRaisesRegex(ValueError, 'mismatch: name'):
            shelf.replace_asset(self.root, 'one', *shelf.validate(self.root, 'one'), client, None, None)
        client.request.assert_not_called()

    def test_manifest_migration(self):
        path = self.batch / 'upload_manifest.json'
        before = path.read_bytes()
        self.assertEqual(shelf.validate(self.root, 'one')[3]['name'], '261218-1-红色裙装')
        self.assertEqual(path.read_bytes(), before)
        manifest = shelf.read(path)
        manifest['items'].append({'name': '261218-2-错批'})
        path.write_text(json.dumps(manifest))
        invalid = path.read_bytes()
        with self.assertRaises(ValueError):
            shelf.normalize_manifest(self.root)
        self.assertEqual(path.read_bytes(), invalid)
        path.write_bytes(before)
        self.assertEqual(shelf.main(['--root', str(self.root), '--normalize-manifest']), 0)
        self.assertEqual(shelf.read(path)['items'][0]['name'], '261218-1-红色裙装')
        self.assertEqual(shelf.normalize_manifest(self.root)['updated'], 0)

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
        self_meta, sha, self_size = dict(self.meta, name="261218-1-红色裙装"), shelf.digest(self.final), self.final.stat().st_size
        args = shelf.validate(self.root, 'one')
        (self.batch / 'uploaded_assets.json').write_text(json.dumps({'assets': [{'job_id': 'other'}]}))
        with patch.object(shelf, 'duration', return_value=10):
            receipt = shelf.upload(self.root, 'one', *args, Client())
        self.assertEqual(receipt['sha256'], sha)
        self.assertEqual(receipt['name'], '261218-1-红色裙装')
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
                shelf.upload(self.root, 'one', *shelf.validate(self.root, 'one'), client, visual_dedupe=True)
        self.assertFalse(client.uploaded)
        self.assertFalse((self.batch / 'uploaded_assets.json').exists())

    def test_default_upload_skips_visual_dedupe(self):
        class Client:
            def ensure_login(self): pass
            def find_existing(self, hashes): return {}
            def list_assets(self, **kwargs): raise AssertionError('default upload must not list candidates')
            def download_url(self, asset_id): raise AssertionError('default upload must not download candidates')
            def upload(self, path, meta): return {'id': 'remote'}
            def get_asset(self, id):
                return {'id': id, **self_meta, 'sha256': sha, 'sizeBytes': self_size}
        self_meta, sha, self_size = dict(self.meta, name='261218-1-红色裙装'), shelf.digest(self.final), self.final.stat().st_size
        with patch.object(shelf, 'duration', side_effect=AssertionError('default upload must not probe duration')):
            receipt = shelf.upload(self.root, 'one', *shelf.validate(self.root, 'one'), Client())
        self.assertEqual(receipt['id'], 'remote')
        self.assertFalse((self.batch / 'shelf-frame-cache').exists())

    def test_candidate_selection_caps_and_prioritizes(self):
        assets = [
            {'id': 'unrelated', 'characterName': '路人', 'durationSeconds': 20, 'contentType': 'video/mp4'},
            {'id': 'missing', 'characterName': '路人', 'contentType': 'video/mp4'},
            {'id': 'same-char', 'characterName': '角色', 'durationSeconds': 12, 'contentType': 'video/mp4'},
            {'id': 'near', 'characterName': '路人', 'durationSeconds': 10.02, 'contentType': 'video/mp4'},
            {'id': 'both', 'characterName': '角色', 'durationSeconds': 10.01, 'contentType': 'video/mp4'},
            {'id': 'exact', 'characterName': '角色', 'durationSeconds': 10, 'contentType': 'video/mp4'},
            {'id': 'image', 'characterName': '角色', 'durationSeconds': 10, 'contentType': 'image/jpeg'},
            {'id': 'exact', 'characterName': '角色', 'durationSeconds': 10, 'contentType': 'video/mp4'},
        ]
        chosen = shelf.select_candidates(assets, self.meta, 10.0)
        self.assertEqual([item['id'] for item in chosen], ['exact', 'both', 'near'])

        class Client:
            uploaded = False
            def __init__(self): self.downloaded = []
            def ensure_login(self): pass
            def find_existing(self, hashes): return {}
            def list_assets(self, **kwargs): return assets
            def download_url(self, asset_id):
                self.downloaded.append(asset_id)
                return ('mock', None)
            def download(self, url, dest): dest.write_bytes(b'mock')
            def upload(self, path, meta):
                self.uploaded = True
                return {'id': 'remote'}
            def get_asset(self, id):
                return {'id': id, **self_meta, 'sha256': sha, 'sizeBytes': self_size}
        client = Client()
        self_meta, sha, self_size = dict(self.meta, name='261218-1-红色裙装'), shelf.digest(self.final), self.final.stat().st_size

        def fake_frames(path):
            return [bytes([10]) * 4096 if path == self.final else bytes([50]) * 4096]

        with patch.object(shelf, 'duration', return_value=10), patch.object(shelf, 'frames', side_effect=fake_frames):
            shelf.upload(self.root, 'one', *shelf.validate(self.root, 'one'), client, visual_dedupe=True)
        self.assertTrue(client.uploaded)
        self.assertEqual(client.downloaded, ['exact', 'both', 'near'])

    def test_candidate_frames_are_cached_between_uploads(self):
        candidate = {'id': 'cand', 'characterName': '角色', 'durationSeconds': 10, 'sha256': 'candhash', 'sizeBytes': 7, 'contentType': 'video/mp4'}

        class Client:
            def __init__(self):
                self.downloads = 0
                self.uploads = 0
            def ensure_login(self): pass
            def find_existing(self, hashes): return {}
            def list_assets(self, **kwargs): return [candidate]
            def download_url(self, asset_id): return ('mock', None)
            def download(self, url, dest): self.downloads += 1; dest.write_bytes(b'mock')
            def upload(self, path, meta): self.uploads += 1; return {'id': 'remote'}
            def get_asset(self, id):
                return {'id': id, **self_meta, 'sha256': sha, 'sizeBytes': self_size}
        client = Client()
        self_meta, sha, self_size = dict(self.meta, name='261218-1-红色裙装'), shelf.digest(self.final), self.final.stat().st_size

        def fake_frames(path):
            return [bytes([10]) * 4096 if path == self.final else bytes([50]) * 4096]

        args = shelf.validate(self.root, 'one')
        with patch.object(shelf, 'duration', return_value=10), patch.object(shelf, 'frames', side_effect=fake_frames):
            shelf.upload(self.root, 'one', *args, client, visual_dedupe=True)
            shelf.upload(self.root, 'one', *args, client, visual_dedupe=True)
        self.assertEqual(client.downloads, 1)
        self.assertEqual(client.uploads, 2)
        self.assertTrue(list((self.batch / 'shelf-frame-cache').glob('cand-*.bin')))

    def test_mad_and_remote_readback(self):
        a = [bytes([10]) * 4096, bytes([20]) * 4096]
        self.assertEqual(shelf.mad(a, a), 0)
        self.assertEqual(shelf.mad(a, [bytes([14]) * 4096, bytes([24]) * 4096]), 4)
        asset = {'id': 'id', **self.meta, 'sha256': 'h', 'sizeBytes': 5}
        shelf.verify(asset, self.meta, 'h', 5)
        asset['characterName'] = 'other'
        with self.assertRaises(ValueError): shelf.verify(asset, self.meta, 'h', 5)

if __name__ == '__main__': unittest.main()
