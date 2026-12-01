"""A/B one recording (native minimap ROI only); writes no frames or coordinates to disk."""
import argparse
from collections import Counter
from itertools import groupby
import json
import math
from pathlib import Path
import sys
from time import perf_counter

import cv2
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from susu_data import areas
from susu_tracker import tracker_for
from vision import ROI


def report(rows):
    accepted = [r for r in rows if r[1]]
    losses = [list(g) for ok, g in groupby(rows, key=lambda r:r[1]) if not ok]
    return dict(samples=len(rows), accepted=len(accepted), first_fix_s=accepted[0][0] if accepted else None,
                longest_loss_samples=max(map(len,losses), default=0),
                accepted_by_method=dict(Counter(r[2] for r in accepted)),
                update_ms_p50_p95=np.percentile([r[3] for r in rows],[50,95]).round(2).tolist())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('video', type=Path);parser.add_argument('--weights', type=Path,required=True)
    parser.add_argument('--device',default='cpu');parser.add_argument('--area',default='100000')
    parser.add_argument('--seconds',type=float);args=parser.parse_args()
    cv2.setNumThreads(2);cv2.setRNGSeed(7)
    area=next(a for a in areas() if a['id']==args.area)
    base=tracker_for(area);trial=tracker_for(area, loftr_weights=args.weights, device=args.device)
    cap=cv2.VideoCapture(str(args.video));fps=cap.get(cv2.CAP_PROP_FPS)
    if not cap.isOpened() or fps<=0:parser.error('video could not be decoded')
    a,b=[],[]; agreement=[]; idx=0;k=0;x,y,w,h=ROI
    try:
        while cap.grab():
            if idx==round(k*fps/5):
                t=k/5
                if args.seconds is not None and t>=args.seconds:break
                ok,f=cap.retrieve()
                if not ok or f.shape[:2]!=(1080,1920):raise ValueError('need 1920x1080 recording')
                frame=cv2.cvtColor(f[y:y+h,x:x+w],cv2.COLOR_BGR2RGB)
                measured=[]
                for tracker, rows in ((base,a),(trial,b)):
                    begin=perf_counter();pos,valid,_=tracker.update(frame,t)
                    rows.append((t,bool(valid),tracker.last_method,(perf_counter()-begin)*1000));measured.append(pos if valid else None)
                if all(p is not None for p in measured):agreement.append(math.dist(*measured))
                k+=1
            idx+=1
    finally:cap.release()
    print(json.dumps({'baseline':report(a),'experiment':report(b),'first_42s': [report([r for r in rows if r[0]<42]) for rows in (a,b)],'common_samples':len(agreement),'common_position_delta_p95':round(float(np.percentile(agreement,95)),2) if agreement else None},indent=2))

if __name__=='__main__':main()
