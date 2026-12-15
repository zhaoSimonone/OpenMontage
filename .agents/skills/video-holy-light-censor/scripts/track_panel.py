#!/usr/bin/env python3
"""Track the upper edge of a coloured panel in one continuous shot.

This is a geometric colour heuristic, not a semantic body detector. Review the
annotated evidence before using its output for concealment.
"""
import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np


def numbers(text, n, cast=int):
    try:
        values = tuple(cast(x) for x in text.split(','))
        if len(values) != n or not np.isfinite(values).all():
            raise ValueError()
        return values
    except ValueError:
        raise argparse.ArgumentTypeError(f'expected {n} comma-separated numbers')


def detect(frame, args, previous=None):
    x, y, w, h = args.roi
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x+w > frame.shape[1] or y+h > frame.shape[0]:
        raise ValueError('ROI is outside the frame')
    hsv = cv2.cvtColor(frame[y:y+h, x:x+w], cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(args.hsv_low, np.uint8), np.array(args.hsv_high, np.uint8))
    kw, kh = args.kernel
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((kh, kw), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    candidates = [i for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] >= args.min_area
                  and stats[i, cv2.CC_STAT_TOP] + stats[i, cv2.CC_STAT_HEIGHT] > args.min_bottom]
    if not candidates:
        raise ValueError('no qualifying HSV component')
    component = max(candidates, key=lambda i: stats[i, cv2.CC_STAT_AREA])
    selected = labels == component
    rows = np.flatnonzero(selected.sum(axis=1) > args.row_min)
    if not len(rows):
        raise ValueError('component has no sufficiently wide opening row')
    top = int(rows[0])
    scale = 1 + max(0, (top - args.scale_origin) / args.scale_divisor)
    sample = top + int(args.sample_offset * scale)
    if sample >= h or not selected[sample].any():
        raise ValueError('component absent at light-centre sample row')
    cx = x + int(np.median(np.flatnonzero(selected[sample]))) + args.light_offset[0]
    cy = y + top + int(args.light_offset[1] * scale)
    raw = [cx, cy]
    if previous is not None:
        cx = round(args.smooth * cx + (1-args.smooth) * previous[0])
        cy = round(args.smooth * cy + (1-args.smooth) * previous[1])
    rx, ry = (max(1, round(v * scale)) for v in args.radius)
    details = {'raw_center': raw, 'center': [cx, cy], 'radius': [rx, ry],
               'opening_y': y + top, 'sample_y': y + sample,
               'component_area': int(stats[component, cv2.CC_STAT_AREA]), 'scale': scale}
    return [cx-rx, cy-ry, 2*rx, 2*ry], details, selected


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--input', required=True); p.add_argument('--output', required=True)
    p.add_argument('--evidence', required=True, help='new directory for annotated frames and report')
    p.add_argument('--start-frame', type=int, required=True); p.add_argument('--end-frame', type=int, required=True, help='exclusive')
    p.add_argument('--roi', type=lambda s: numbers(s, 4), required=True, help='x,y,width,height')
    p.add_argument('--hsv-low', type=lambda s: numbers(s, 3), default=(0,25,95))
    p.add_argument('--hsv-high', type=lambda s: numbers(s, 3), default=(32,140,255))
    p.add_argument('--kernel', type=lambda s: numbers(s, 2), default=(9,31), help='opening width,height')
    p.add_argument('--min-area', type=int, default=1); p.add_argument('--min-bottom', type=int, default=550, help='minimum component bottom in ROI pixels, exclusive')
    p.add_argument('--row-min', type=int, default=28, help='opening row must have more than this many pixels')
    p.add_argument('--sample-offset', type=float, default=65); p.add_argument('--light-offset', type=lambda s: numbers(s, 2), default=(0,64), help='x offset and scaled y offset from opening')
    p.add_argument('--radius', type=lambda s: numbers(s, 2), default=(90,95), help='box half-width,half-height')
    p.add_argument('--scale-origin', type=float, default=80); p.add_argument('--scale-divisor', type=float, default=820)
    p.add_argument('--smooth', type=float, default=.55, help='current-frame weight, 1 disables smoothing')
    a = p.parse_args(argv)
    if (a.start_frame < 0 or a.end_frame <= a.start_frame or not 0 < a.smooth <= 1
        or a.scale_divisor <= 0 or min(a.kernel) <= 0 or min(a.radius) <= 0 or a.min_area <= 0
        or a.row_min < 0 or a.sample_offset < 0 or any(l < 0 or l > h or h > m for l,h,m in zip(a.hsv_low,a.hsv_high,(179,255,255)))):
        p.error('invalid frame range, thresholds, smoothing, size, or scale')
    evidence = Path(a.evidence)
    evidence.mkdir(parents=True, exist_ok=False)
    cap = cv2.VideoCapture(a.input)
    rows, records, previous = [], [], None
    failure = None
    try:
        if not cap.isOpened():
            raise ValueError('cannot open input video')
        for i in range(a.end_frame):
            ok, frame = cap.read()
            if not ok:
                raise ValueError(f'cannot decode source frame {i}')
            if i < a.start_frame:
                continue
            try:
                box, detail, mask = detect(frame, a, previous)
            except ValueError as exc:
                cv2.imwrite(str(evidence / f'{i:06d}_failure.png'), frame)
                raise ValueError(f'frame {i}: {exc}') from exc
            previous = detail['center']; rows.append([i-a.start_frame, *box])
            detail.update(source_frame=i, relative_frame=i-a.start_frame, box=box)
            records.append(detail)
            x,y,w,h = a.roi
            overlay = frame.copy(); region = overlay[y:y+h,x:x+w]; region[mask] = (0,255,0)
            annotated = cv2.addWeighted(frame, .7, overlay, .3, 0)
            cv2.rectangle(annotated, (x,y), (x+w-1,y+h-1), (255,0,0), 2)
            bx,by,bw,bh = box
            cv2.rectangle(annotated, (bx,by), (bx+bw,by+bh), (0,0,255), 2)
            cv2.circle(annotated, tuple(previous), 4, (0,0,255), -1)
            if not cv2.imwrite(str(evidence / f'{i:06d}.png'), annotated):
                raise ValueError(f'cannot write evidence frame {i}')
        with open(a.output, 'x', encoding='utf-8') as out:
            out.write(json.dumps(rows, ensure_ascii=False, indent=2)+'\n')
    except (ValueError, OSError) as exc:
        failure = str(exc)
    finally:
        cap.release()
        (evidence / 'report.json').write_text(json.dumps({'status': 'failed' if failure else 'ok', 'error': failure,
            'input': a.input, 'start_frame': a.start_frame, 'end_frame_exclusive': a.end_frame,
            'parameters': vars(a), 'frames': records}, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    if failure:
        print(failure, file=sys.stderr); return 1
    print(json.dumps({'track': a.output, 'evidence': str(evidence), 'frames': len(rows)}))
    return 0


if __name__ == '__main__':
    sys.exit(main())
