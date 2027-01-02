#!/usr/bin/env python3
"""Validate one delivered job offline; optionally deduplicate and upload to AIGC Shelf."""
from __future__ import annotations
import argparse
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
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


PREFIX = re.compile(r'([0-9]{6})-([1-9][0-9]*)-')
DATE_DIR = re.compile(r'((?:20)?[0-9]{6}|[0-9]{4})视频')
BATCH_DIR = re.compile(r'第([0-9]+|[一二三四五六七八九十两]+)批')
DIGITS = '零一二三四五六七八九'


def batch_number(token):
    if token.isdecimal():
        number = int(token)
        if number > 0:
            return number
    token = token.replace('两', '二')
    if re.fullmatch('[一二三四五六七八九]?十[一二三四五六七八九]?', token):
        tens, units = token.split('十')
        return 10 * DIGITS.index(tens or '一') + DIGITS.index(units or '零')
    if len(token) == 1 and token in DIGITS[1:]:
        return DIGITS.index(token)
    raise ValueError(f'无法识别批次号: {token}')


def check_date(value):
    try:
        date(2000 + int(value[:2]), int(value[2:4]), int(value[4:]))
    except ValueError as exc:
        raise ValueError(f'批次日期无效: {value}') from exc


def asset_name(root, name, batch_prefix=None):
    """Resolve one upload title without rewriting the manifest or local files."""
    if not isinstance(name, str):
        raise ValueError('缺少素材标题')
    existing = PREFIX.match(name)
    title = name[existing.end():] if existing else name
    if (not 1 <= len(title) <= 32 or title != title.strip() or any(c in title for c in '.·')
            or re.match(r'^[0-9]{6}-', title)):
        raise ValueError('原标题须为 1–32 字，禁用 . 或 ·，不能重复或误写批次前缀')
    if batch_prefix is not None and (not isinstance(batch_prefix, str) or not PREFIX.fullmatch(batch_prefix)):
        raise ValueError('batchPrefix 格式应为 YYMMDD-批次号-')
    if existing and batch_prefix and existing[0] != batch_prefix:
        raise ValueError('素材前缀与 batchPrefix 不一致')
    explicit = batch_prefix or (existing[0] if existing else None)
    dates, numbers = set(), set()
    for part in root.parts:
        day = DATE_DIR.fullmatch(part)
        batch = BATCH_DIR.fullmatch(part)
        if day:
            value = day[1][-6:]
            if len(value) == 4:
                # A saved prefix pins the year when reopening an MMDD batch next year.
                year = explicit[:2] if explicit else f'{date.today().year % 100:02d}'
                value = year + value
            dates.add(value)
        if batch:
            numbers.add(batch_number(batch[1]))
    if explicit:
        day, number, _ = explicit.split('-')
        dates.add(day)
        numbers.add(int(number))
    if len(dates) > 1 or len(numbers) > 1:
        raise ValueError('日期或批次与 ROOT 不一致')
    if not dates or not numbers:
        raise ValueError('ROOT 缺少日期或批次，请在清单提供 batchPrefix 或完整标题')
    day = dates.pop()
    check_date(day)
    return f'{day}-{numbers.pop()}-{title}'


def manifest_prefix(manifest):
    """Pin one common prefix, independent of the order of old and bare titles."""
    prefix = manifest.get('batchPrefix')
    for item in manifest.get('items', []):
        if not isinstance(item, dict):
            raise ValueError('无效的上传清单条目')
        name = item.get('name')
        match = PREFIX.match(name) if isinstance(name, str) else None
        if match:
            if prefix is not None and prefix != match[0]:
                raise ValueError('上传清单包含不同批次前缀')
            prefix = match[0]
    return prefix


def normalize_manifest(root):
    """Optional, offline bulk migration. Validate every name before replacing the file."""
    path = root / '_batch' / 'upload_manifest.json'
    manifest = read(path)
    items = manifest.get('items')
    if not isinstance(items, list) or not items:
        raise ValueError('上传清单缺少 items')
    prefix = manifest_prefix(manifest)
    changed = 0
    for item in items:
        name = asset_name(root, item.get('name'), prefix)
        prefix = PREFIX.match(name)[0]
        if item['name'] != name:
            item['name'] = name
            changed += 1
    if changed or manifest.get('batchPrefix') != prefix:
        manifest['batchPrefix'] = prefix
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as f:
            temp = Path(f.name)
            json.dump(manifest, f, ensure_ascii=False, indent=2)
            f.write('\n')
        temp.replace(path)
    return {'batchPrefix': prefix, 'updated': changed, 'items': len(items)}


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
    manifest = read(batch / 'upload_manifest.json')
    items = manifest.get('items', [])
    matches = [x for x in items if isinstance(x, dict) and x.get('path') == str(final)]
    if len(matches) != 1:
        raise ValueError('manifest must contain exactly one final path')
    item = matches[0]
    name, tags, character = item.get('name'), item.get('tags'), item.get('characterName')
    name = asset_name(root, name, manifest_prefix(manifest))
    if (not isinstance(tags, list) or not 3 <= len(tags) <= 5
            or any(not isinstance(t, str) or not t.strip() or t != t.strip() for t in tags)
            or len(set(tags)) != len(tags)):
        raise ValueError('tags must be 3–5 distinct nonempty strings')
    if not isinstance(character, str) or not character.strip() or character != character.strip():
        raise ValueError('characterName is required')
    if item.get('folder') != '我的创作':
        raise ValueError('folder must be 我的创作')
    metadata = dict(name=name, folder=item['folder'], tags=tags, characterName=character)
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


MAX_CANDIDATES = 3
CACHE_DIRNAME = 'shelf-frame-cache'
FRAME_BYTES = 64 * 64


def candidate_rank(asset, character, dur):
    """Rank a comparable asset; None means it is not a candidate.

    Same character AND near/unknown duration ranks first, then near duration,
    then same character, then unknown-duration assets. Lower rank tuple wins.
    """
    remote_dur = asset.get('durationSeconds')
    try:
        diff = abs(float(remote_dur) - dur)
    except (TypeError, ValueError):
        diff = None
    same_character = asset.get('characterName') == character
    near = diff is not None and diff < 0.04
    if not (same_character or near or diff is None):
        return None
    if same_character and (near or diff is None):
        tier = 0
    elif near:
        tier = 1
    elif same_character:
        tier = 2
    else:
        tier = 3
    return (tier, diff if diff is not None else float('inf'), str(asset.get('id') or ''))


def select_candidates(assets, meta, dur, limit=MAX_CANDIDATES):
    ranked = []
    seen = set()
    for asset in assets:
        content_type = asset.get('contentType')
        if content_type and not str(content_type).startswith('video/'):
            continue
        asset_id = asset.get('id')
        if asset_id is not None:
            if asset_id in seen:
                continue
            seen.add(asset_id)
        rank = candidate_rank(asset, meta['characterName'], dur)
        if rank is not None:
            ranked.append((rank, asset))
    ranked.sort(key=lambda pair: pair[0])
    return [asset for _, asset in ranked[:max(0, limit)]]


def cache_path(root, asset):
    identity = ':'.join(str(asset.get(key, '')) for key in ('id', 'sha256', 'sizeBytes', 'durationSeconds'))
    tag = hashlib.sha256(identity.encode('utf-8')).hexdigest()[:16]
    safe_id = str(asset.get('id') or 'unknown').replace('/', '_')
    return root / '_batch' / CACHE_DIRNAME / f'{safe_id}-{tag}.bin'


def read_cached_frames(path):
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if not raw or len(raw) % FRAME_BYTES:
        return None
    return [raw[i:i + FRAME_BYTES] for i in range(0, len(raw), FRAME_BYTES)]


def write_cached_frames(path, items):
    payload = b''.join(items)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temp = Path(f.name)
            try:
                f.write(payload)
            except BaseException:
                temp.unlink(missing_ok=True)
                raise
        temp.replace(path)
    except OSError:
        pass  # Cache writes are best-effort and must not block upload.


def candidate_frames(root, asset, client, tmp):
    cache = cache_path(root, asset)
    cached = read_cached_frames(cache)
    if cached is not None:
        return cached
    dest = Path(tmp) / 'candidate'
    url, _ = client.download_url(asset['id'])
    client.download(url, dest)
    decoded = frames(dest)
    write_cached_frames(cache, decoded)
    return decoded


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


def upload(root, jid, final, compare, sha, meta, client, visual_dedupe=False):
    path = root / '_batch' / 'uploaded_assets.json'
    data = read(path) if path.exists() else {'assets': []}
    if not isinstance(data.get('assets'), list) or any(not isinstance(r, dict) for r in data['assets']):
        raise ValueError('invalid existing receipts')
    client.ensure_login()
    if client.find_existing([sha]):
        raise ValueError('exact hash already exists; stopped')
    if visual_dedupe:
        dur = duration(final)
        candidates = select_candidates(client.list_assets(folder='我的创作'), meta, dur)
        if candidates:
            reference = frames(final)
            with tempfile.TemporaryDirectory() as tmp:
                for asset in candidates:
                    if not asset.get('id'):
                        raise ValueError('candidate has no id')
                    cand = candidate_frames(root, asset, client, tmp)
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
    if current.get('id') != asset_id:
        raise ValueError('existing remote asset id mismatch')
    for key in ('name', 'folder', 'characterName'):
        if current.get(key) != meta[key]:
            raise ValueError('existing remote field mismatch: ' + key)
    if sorted(current.get('tags') or []) != sorted(meta['tags']):
        raise ValueError('existing remote field mismatch: tags')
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
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--job')
    mode.add_argument('--normalize-manifest', action='store_true', help='离线校验并写入整批标题前缀')
    parser.add_argument('--upload', action='store_true', help='authorized network preflight and upload')
    parser.add_argument('--replace', action='store_true', help='replace the existing AIGC asset file recorded in uploaded_assets.json instead of creating a new asset')
    parser.add_argument('--visual-dedupe', action='store_true', help='opt in to downloading up to 3 candidate videos for visual duplicate comparison')
    parser.add_argument('--client-dir', type=Path, default=Path('/Users/macbook/Desktop/dev/code/aigc-workbench/skills/aigc-asset-upload/scripts'))
    args = parser.parse_args(argv)
    try:
        root = args.root.expanduser().resolve()
        if args.normalize_manifest:
            if args.upload or args.replace:
                raise ValueError('--normalize-manifest 仅限离线使用')
            print(json.dumps(normalize_manifest(root), ensure_ascii=False))
            return 0
        final, compare, sha, meta = validate(root, args.job)
        print(json.dumps({'job_id': args.job, 'path': str(final), 'sha256': sha, 'metadata': meta, 'mode': ('replace' if args.replace else 'upload') if args.upload else 'offline'}, ensure_ascii=False))
        if args.upload:
            sys.path.insert(0, str(args.client_dir))
            from upload_assets import Client, DEFAULT_API, MultipartBody, sniff_mime_type
            client = Client(os.environ.get('AIGC_SHELF_URL', DEFAULT_API))
            if args.replace:
                receipt = replace_asset(root, args.job, final, compare, sha, meta, client, MultipartBody, sniff_mime_type)
            else:
                receipt = upload(root, args.job, final, compare, sha, meta, client, visual_dedupe=args.visual_dedupe)
            print(json.dumps(receipt, ensure_ascii=False))
            try:
                from helm_register import register_artifact
                register_artifact(
                    final, task_id=args.job, project=str(root),
                    external={
                        "aigc_asset_id": receipt.get("id"),
                        "aigc_asset_name": receipt.get("name"),
                        "batch_root": str(root),
                        "job_id": args.job,
                    },
                    note=("replaced" if args.replace else "uploaded"),
                )
            except Exception:
                pass
        return 0
    except Exception as error:
        print(f'已停止：{error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
