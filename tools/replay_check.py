"""Prepare the bundled map from the start map, then score independent replay frames."""
import argparse
import json
import math
import os
from pathlib import Path
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vision import ROI, Tracker

def configured_path(name):
    value = os.environ.get(name)
    return Path(value).expanduser() if value else None


STATIC = configured_path('AZUR_STATIC_VIDEO')
MOVING = configured_path('AZUR_MOVING_VIDEO')
ASSETS = ROOT / 'assets'
CROP = 400,160,1120,760


def open_video(path):
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise OSError(f'Cannot open recording: {path}')
    return cap


def frame_at(cap,t):
    cap.set(cv2.CAP_PROP_POS_MSEC,1000*t)
    ok,frame = cap.read()
    if not ok or frame.shape[:2] != (1080,1920):
        raise ValueError(f'Expected 1920x1080 video frame at {t:.1f}s')
    return frame


def image_write(name,pixels):
    ok, encoded = cv2.imencode(Path(name).suffix,pixels)
    if not ok:
        raise OSError(f'Cannot encode {name}')
    encoded.tofile(ASSETS / name)


def ensure_assets(moving=MOVING, force=False):
    ASSETS.mkdir(exist_ok=True)
    manifest = ASSETS / 'map-source.json'
    if not force and manifest.exists() and (ASSETS / 'map.png').is_file():
        return json.loads(manifest.read_text(encoding='utf-8'))
    if not moving or not Path(moving).is_file():
        raise ValueError('Provide a recording with --moving or AZUR_MOVING_VIDEO.')
    cap = open_video(moving)
    try:
        base = frame_at(cap,4.0)
    finally:
        cap.release()
    source = '原始录屏'
    x,y,w,h = CROP
    image_write('map.png',base[y:y+h,x:x+w])
    meta = dict(map_id='azur-recording-20261201',version='1',source=source,width=w,height=h,points=[[560,380],[704,345],[883,308]],crop=list(CROP),map_seconds=4.0)
    manifest.write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    return meta


def replay(path,stop,start):
    cap = open_video(path)
    tracker = Tracker()
    fps = cap.get(cv2.CAP_PROP_FPS)
    rows = []
    x,y,w,h = ROI
    try:
        next_frame = 0
        for step in range(round(start*5),round(stop*5)+1):
            t = step/5
            index = round(t*fps)
            if next_frame == 0 and index > 0:
                cap.set(cv2.CAP_PROP_POS_FRAMES,index)
                next_frame = index
            while next_frame <= index:
                if not cap.grab():
                    raise OSError(f'Unexpected end of {path} at {t}s')
                next_frame += 1
            ok,frame = cap.retrieve()
            if not ok:
                raise OSError(f'Cannot decode {path} at {t}s')
            rgb = cv2.cvtColor(frame[y:y+h,x:x+w],cv2.COLOR_BGR2RGB)
            xy,trusted,votes = tracker.update(rgb,t)
            rows.append((t,xy,trusted,votes))
    finally:
        cap.release()
    return rows,tracker


def endpoint(moving):
    # The held-out map centers its arrow at screen (960,540). Transfer its center
    # to the start map by matching four distant terrain blocks at native scale.
    cap = open_video(moving)
    try:
        end = cv2.cvtColor(frame_at(cap,30.0),cv2.COLOR_BGR2GRAY)
    finally:
        cap.release()
    terrain = cv2.imdecode(np.fromfile(ASSETS/'map.png',np.uint8),cv2.IMREAD_GRAYSCALE)
    positions = []
    for dx,dy in [(-240,-150),(-240,130),(-100,190),(65,-170)]:
        tile = end[540+dy:540+dy+80,960+dx:960+dx+80]
        _,score,_,(x,y) = cv2.minMaxLoc(cv2.matchTemplate(terrain,tile,cv2.TM_CCOEFF_NORMED))
        if score>0.85:
            positions.append((x-dx,y-dy))
    if len(positions)<3 or np.max(np.ptp(positions,axis=0))>3:
        raise ValueError(f'Held-out map registration insufficient: {positions}')
    return np.median(positions,axis=0).tolist()


def measure(static,moving):
    meta = ensure_assets(moving)
    if meta['source'] != '原始录屏':
        raise ValueError('Replay scoring requires the original-resolution map. Use --prepare-assets with --moving.')
    still,tracker = replay(static,12,7)
    window = [r for r in still if r[0]>=8]
    drift = (max(math.dist(window[0][1],r[1]) for r in window)/tracker.scale if all(r[2] for r in window) else None)
    run,tracker = replay(moving,28,4.6)
    samples = [r for r in run if 5<=r[0]<28]
    trusted = [r for r in samples if r[2]]
    target = endpoint(moving)
    last = trusted[-1] if trusted else (None,None,False,0)
    error = math.dist(target,last[1]) if last[1] else None
    previous = tracker.position
    lost = tracker.update(np.zeros((180,180,3),np.uint8),28.2)
    cap = open_video(moving)
    try:
        x,y,w,h = ROI
        restored = cv2.cvtColor(frame_at(cap,27.8)[y:y+h,x:x+w],cv2.COLOR_BGR2RGB)
    finally:
        cap.release()
    first = tracker.update(restored,28.4)
    second = tracker.update(restored,28.6)
    near = min(samples, key=lambda r:abs(r[0]-14.2))
    result = dict(static_window_s=[8,12],static_samples=len(window),static_trusted=sum(r[2] for r in window),max_drift_minimap_px=drift,
                  moving_window_s='[5,28)',moving_samples=len(samples),moving_trusted=len(trusted),trusted_fraction=len(trusted)/len(samples),heldout_xy=target,
                  last_trusted_s=last[0],last_trusted_xy=last[1],endpoint_error_map_px=error,scale=tracker.scale,point_at_14_2s=near[1] if near[2] else None,
                  reacquired_on_second_sample=(not first[1] and second[1]),occlusion_freeze=(previous is not None and lost[0]==previous and not lost[1]))
    result['passed'] = bool(drift is not None and drift<=3 and result['trusted_fraction']>=0.95 and error is not None and error<=8 and last[0]>=27.6 and result['occlusion_freeze'] and result['reacquired_on_second_sample'])
    return result


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--static',type=Path,default=STATIC)
    parser.add_argument('--moving',type=Path,default=MOVING)
    parser.add_argument('--prepare-assets',action='store_true')
    parser.add_argument('--assets-only',action='store_true')
    args = parser.parse_args()
    if not args.moving or not args.moving.is_file():
        parser.error('provide a recording with --moving or AZUR_MOVING_VIDEO')
    if not args.assets_only and (not args.static or not args.static.is_file()):
        parser.error('provide a recording with --static or AZUR_STATIC_VIDEO')
    if args.prepare_assets or args.assets_only:
        print(json.dumps(ensure_assets(args.moving,force=True),ensure_ascii=False))
    if not args.assets_only:
        result = measure(args.static,args.moving)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        (ASSETS/'replay-results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        sys.exit(0 if result['passed'] else 1)
