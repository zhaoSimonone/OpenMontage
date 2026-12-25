#!/usr/bin/env python3
"""Validate one delivered job offline; optionally deduplicate and upload to AIGC Shelf."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def validate(root, jid):
    if not jid or Path(jid).name != jid or jid in ('.', '..'):
        raise ValueError('invalid job id')
    batch = root / '_batch'
    job = read(batch / jid / 'job.json')
    if job.get('job_id') != jid or job.get('status') != 'delivered':
        raise ValueError('job id or delivered status mismatch')
    delivered = job.get('delivered')
    if not isinstance(delivered, list) or len(delivered) != 2:
        raise ValueError('delivered must contain final and comparison')
    final, compare = (Path(p) for p in delivered)
    folder = Path(job['folder'])
    if (folder.is_symlink() or folder.parent != root or not folder.is_dir()
            or any(not p.is_absolute() or p.parent != folder or p.is_symlink() or not p.is_file() for p in (final, compare))
            or final == compare or final.name.startswith('对比') or not compare.name.startswith('对比')):
        raise ValueError('invalid delivered paths or order')
    review = job.get('review') or {}
    visual = job.get('visual') or {}
    sha = digest(final)
    if review.get('pass') is not True or review.get('sha256') != sha or visual.get('sha256') != sha:
        raise ValueError('final review or visual hash mismatch')
    if (not (review.get('cut_audit') or {}).get('paired_pages')
            or visual.get('original_cuts_checked') is not True
            or visual.get('blue_returns_checked') is not True or not visual.get('cut_notes')):
        raise ValueError('missing original cut and blue return review')
    if review.get('compare_sha256') != digest(compare):
        raise ValueError('comparison hash mismatch')
    items = read(batch / 'upload_manifest.json').get('items', [])
    matches = [x for x in items if isinstance(x, dict) and x.get('path') == str(final)]
    if len(matches) != 1:
        raise ValueError('manifest must contain exactly one final path')
    item = matches[0]
    name, tags, character = item.get('name'), item.get('tags'), item.get('characterName')
    if not isinstance(name, str) or name != name.strip() or not 1 <= len(name) <= 32 or any(c in name for c in '.·'):
        raise ValueError('invalid title')
    if (not isinstance(tags, list) or not 3 <= len(tags) <= 5
            or any(not isinstance(t, str) or not t.strip() or t != t.strip() for t in tags)
            or len(set(tags)) != len(tags)):
        raise ValueError('tags must be 3–5 distinct nonempty strings')
    if not isinstance(character, str) or not character.strip() or character != character.strip():
        raise ValueError('characterName is required')
    if item.get('folder') != '我的创作':
        raise ValueError('folder must be 我的创作')
    metadata = {k: item[k] for k in ('name', 'folder', 'tags', 'characterName')}
    return final, compare, sha, metadata


def duration(path):
    result = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(path)], check=True, capture_output=True, text=True)
    value = float(result.stdout.strip())
    if not 0 < value < float('inf'):
        raise ValueError('invalid video duration')
    return value


def frames(path):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vf', 'fps=2,scale=64:64:flags=area,format=gray', '-f', 'rawvideo', '-'], check=True, capture_output=True).stdout
    if not raw or len(raw) % 4096:
        raise ValueError('cannot decode video frames')
    return [raw[i:i+4096] for i in range(0, len(raw), 4096)]


def mad(a, b):
    if not a or not b:
        raise ValueError('empty frame sequence')
    # Compare evenly spaced frames over the complete reference clip.
    total = 0
    for i, x in enumerate(a):
        y = b[round(i * (len(b)-1) / max(1, len(a)-1))]
        total += sum(abs(u-v) for u, v in zip(x, y))
    return total / (len(a) * 4096)


def verify(asset, meta, sha, size):
    if not asset.get('id'):
        raise ValueError('remote asset has no id')
    for key in ('name', 'folder', 'characterName'):
        if asset.get(key) != meta[key]:
            raise ValueError('remote field mismatch: ' + key)
    if not isinstance(asset.get('tags'), list) or sorted(asset['tags']) != sorted(meta['tags']):
        raise ValueError('remote tags mismatch')
    if asset.get('sha256') != sha or asset.get('sizeBytes') != size:
        raise ValueError('remote hash or size mismatch')


def upload(root, jid, final, compare, sha, meta, client):
    path = root / '_batch' / 'uploaded_assets.json'
    data = read(path) if path.exists() else {'assets': []}
    if not isinstance(data.get('assets'), list) or any(not isinstance(r, dict) for r in data['assets']):
        raise ValueError('invalid existing receipts')
    client.ensure_login()
    if client.find_existing([sha]):
        raise ValueError('exact hash already exists; stopped')
    dur = duration(final)
    candidates = []
    for asset in client.list_assets(folder='我的创作'):
        content_type = asset.get('contentType')
        if content_type and not str(content_type).startswith('video/'):
            continue
        remote_dur = asset.get('durationSeconds')
        try:
            near = abs(float(remote_dur) - dur) < 0.04
        except (TypeError, ValueError):
            near = True  # Missing duration must not silently bypass comparison.
        if asset.get('characterName') == meta['characterName'] or near:
            candidates.append(asset)
    if candidates:
        reference = frames(final)
        with tempfile.TemporaryDirectory() as tmp:
            for asset in candidates:
                if not asset.get('id'):
                    raise ValueError('candidate has no id')
                dest = Path(tmp) / 'candidate'
                url, _ = client.download_url(asset['id'])
                client.download(url, dest)
                cand = frames(dest)
                score = mad(reference, cand)
                if score < 3:
                    # 多条成片共用同一前段素材时整体 MAD 会被前段拉低，尾部也必须足够像才算重复
                    tail = max(1, len(reference) // 4)
                    tail_score = mad(reference[-tail:], cand[-tail:])
                    if tail_score < 3:
                        raise ValueError(f"near duplicate: {asset['id']} MAD={score:.3f} tail={tail_score:.3f}")
    # Recheck immediately before upload and before recording the receipt.
    if validate(root, jid) != (final, compare, sha, meta):
        raise ValueError('job or manifest changed during preflight')
    if digest(final) != sha:
        raise ValueError('final changed during preflight')
    result = client.upload(final, meta)
    if not result.get('id'):
        raise ValueError('upload returned no id; inspect server before retry')
    asset = client.get_asset(result['id'])
    verify(asset, meta, sha, final.stat().st_size)
    if validate(root, jid) != (final, compare, sha, meta):
        raise ValueError('final changed during upload; inspect server before retry')
    receipt = {k: asset[k] for k in ('id', 'name', 'folder', 'tags', 'characterName', 'sha256', 'sizeBytes')}
    receipt.update(job_id=jid, path=str(final))
    # Re-read to preserve receipts written by another task during upload.
    data = read(path) if path.exists() else {'assets': []}
    if not isinstance(data.get('assets'), list) or any(not isinstance(r, dict) for r in data['assets']):
        raise ValueError('invalid existing receipts; inspect server before retry')
    data['assets'] = [r for r in data['assets'] if r.get('job_id') != jid] + [receipt]
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write('\n')
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    temp.replace(path)
    return receipt


def replace_asset(root, jid, final, compare, sha, meta, client, multipart_body, sniff_mime_type):
    path = root / '_batch' / 'uploaded_assets.json'
    data = read(path) if path.exists() else {'assets': []}
    assets = data.get('assets')
    if not isinstance(assets, list) or any(not isinstance(r, dict) for r in assets):
        raise ValueError('invalid existing receipts')
    previous = [r for r in assets if r.get('job_id') == jid]
    if len(previous) != 1 or not previous[0].get('id'):
        raise ValueError('replace requires exactly one existing receipt with id')
    asset_id = previous[0]['id']
    client.ensure_login()
    existing = client.find_existing([sha])
    if existing and any(a.get('id') != asset_id for a in existing.values()):
        raise ValueError('new file hash already exists as another asset; stopped')
    current = client.get_asset(asset_id)
    if not current.get('id'):
        raise ValueError('existing remote asset has no id')
    for key in ('folder', 'characterName'):
        if current.get(key) != meta[key]:
            raise ValueError('existing remote field mismatch: ' + key)
    if current.get('contentType') and not str(current['contentType']).startswith('video/'):
        raise ValueError('existing remote asset is not a video')
    if validate(root, jid) != (final, compare, sha, meta):
        raise ValueError('job or manifest changed during preflight')
    if digest(final) != sha:
        raise ValueError('final changed during preflight')
    mime_type, _ = sniff_mime_type(final)
    if not mime_type.startswith('video/'):
        raise ValueError('final is not a video')
    body = multipart_body(final, mime_type, {})
    try:
        status, payload = client.request(
            'POST', f'/api/assets/{asset_id}/file', body,
            {'Content-Type': body.content_type, 'Content-Length': str(body.length)})
    finally:
        body.file.close()
    if status != 200:
        raise ValueError(f'replace failed: HTTP {status} {payload}; inspect server before retry')
    asset = client.get_asset(asset_id)
    if asset.get('id') != asset_id:
        raise ValueError('remote id changed')
    verify(asset, meta, sha, final.stat().st_size)
    if validate(root, jid) != (final, compare, sha, meta):
        raise ValueError('job or manifest changed during replace; inspect server before retry')
    receipt = {k: asset[k] for k in ('id', 'name', 'folder', 'tags', 'characterName', 'sha256', 'sizeBytes')}
    receipt.update(job_id=jid, path=str(final))
    data = read(path)
    if not isinstance(data.get('assets'), list) or any(not isinstance(r, dict) for r in data['assets']):
        raise ValueError('invalid existing receipts; inspect server before retry')
    data['assets'] = [r for r in data['assets'] if r.get('job_id') != jid] + [receipt]
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write('\n')
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    temp.replace(path)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--job', required=True)
    parser.add_argument('--upload', action='store_true', help='authorized network preflight and upload')
    parser.add_argument('--replace', action='store_true', help='replace the existing AIGC asset file recorded in uploaded_assets.json instead of creating a new asset')
    parser.add_argument('--client-dir', type=Path, default=Path('/Users/macbook/Desktop/dev/code/aigc-workbench/skills/aigc-asset-upload/scripts'))
    args = parser.parse_args(argv)
    try:
        root = args.root.expanduser().resolve()
        final, compare, sha, meta = validate(root, args.job)
        print(json.dumps({'job_id': args.job, 'path': str(final), 'sha256': sha, 'metadata': meta, 'mode': ('replace' if args.replace else 'upload') if args.upload else 'offline'}, ensure_ascii=False))
        if args.upload:
            sys.path.insert(0, str(args.client_dir))
            from upload_assets import Client, DEFAULT_API, MultipartBody, sniff_mime_type
            client = Client(os.environ.get('AIGC_SHELF_URL', DEFAULT_API))
            if args.replace:
                receipt = replace_asset(root, args.job, final, compare, sha, meta, client, MultipartBody, sniff_mime_type)
            else:
                receipt = upload(root, args.job, final, compare, sha, meta, client)
            print(json.dumps(receipt, ensure_ascii=False))
        return 0
    except Exception as error:
        print(f'已停止：{error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
